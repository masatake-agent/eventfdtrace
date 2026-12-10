# METACODE.md — `eventfdtrace` 仕様書およびAI向け保守・移植指示書

## 0. この文書（METACODE）の位置づけ

`eventfdtrace` は、Linux の `eventfd` オブジェクトを検査・トレースし、プロセスとカーネル（または
プロセス同士）が `eventfd` を介してどのように通信しているかを解明するツールである。

この種のツールは、宿命的に **Linux カーネルの内部実装（非公開データ構造や内部関数シグネチャ）** に
依存する。そのため、カーネルのバージョンアップやディストリビューション固有のバックポートに
よって、将来いずれかの環境で動かなくなる可能性がある。

従来であれば、ソースコード内に膨大なバージョン分岐（`#ifdef` 等）を抱え込む必要があった。
しかし、**実行環境にカーネルの debuginfo やソースコードが存在し、AIエージェントが利用できる
前提**であれば、アプローチを根本から変えることができる。

すなわち、**「ツールが満たすべき目的・CLI仕様（ユーザ向けマニュアル）」**と、**「カーネル内部の
どの機構をどう参照してその仕様を実現するか、また動かなくなったときにAIがどのように調査・
修正・再実装すべきか（AI向け設計・保守指示書）」**を明文化して保守すればよい。

この文書 `METACODE.md` は、開発者の経験と知見を凝縮した「メタコード」であり、以下の2つの
役割を兼ねる：

1. **ユーザ向けマニュアル（manページ相当）**:
   `eventfdtrace` の目的、概念、CLIのサブコマンド・オプション仕様、および典型的な解析手順。
2. **AIエージェント向けの実装・移植・修復指示書**:
   ターゲット環境のカーネルで `eventfdtrace` が動作しない場合に、AIがカーネルのソースコードや
   debuginfo を調べて問題を特定し、ツールを修正（あるいは環境に合わせて再構築）するための指針。

---

## 1. 背景と目的

`eventfd` はプロセス間通信（User $\leftrightarrow$ User）だけでなく、プロセスとカーネル間の
イベント通知（User $\leftrightarrow$ Kernel、さらには Kernel $\leftrightarrow$ Kernel）にも広く
使われている。

- **プロセス間通信（User $\leftrightarrow$ User）の場合**:
  `/proc/[pid]/fdinfo/[fd]` に露出された `eventfd-id` を用いて、`lsfd`（または `lsof`）の
  `ENDPOINTS` カラムで通信相手プロセスを特定できる。さらに両端のプロセスに `strace -k` を
  アタッチすれば、どのコードパスで `eventfd` を読み書きしているかを説明できる。
- **カーネルが関与する通信（User $\leftrightarrow$ Kernel / Kernel $\leftrightarrow$ Kernel）の場合**:
  KVM（`irqfd` / `ioeventfd`）、`vhost`（`kickfd` / `callfd`）、`vfio`、`io_uring`、各種
  デバイスドライバなどは、システムコール（`ioctl` 等）を通じて渡された `fd` からカーネル内部の
  `struct eventfd_ctx *` を取得し、カーネル内のデータ構造から直接参照を保持する。
  これらはプロセスのファイルディスクリプタテーブルに現れないため、`lsfd` だけでは「カーネル内の
  誰が書いているのか／読んでいるのか（待っているのか）」を知ることができない。

`eventfdtrace` は、以下の手段によってこのミッシングリンクを埋める：

1. `(PID, FD)` からカーネル内の `struct eventfd_ctx` インスタンスのアドレス（以下
   `EVENTFDCTX`）を特定する。
2. `EVENTFDCTX` のウェイトキュー（`wqh`）を静的に検査し、その `eventfd` を待っているタスクや
   カーネル内のコールバック関数を特定する。
3. `EVENTFDCTX` に対するカーネル空間またはユーザ空間からの操作（シグナル送信・読み出し・
   ポーリング等）を動的にフックし、発火時のスタックトレースを採取する。

---

## 2. アーキテクチャ方針：2層構造（核となる汎用層とヒューリスティック拡張層）

カーネル内部の変更に対する耐性を高めるため、`eventfdtrace` は特定のサブシステム（KVM等）に
過度に特化させず、以下の2層に分けて設計・維持する。

### 第1層：コア層（汎用・安定）
Linux カーネルの `fs/eventfd.c`、`include/linux/eventfd.h`、および汎用ウェイトキュー
（`include/linux/wait.h`）・VFS（`include/linux/fs.h`）の基本構造のみに依存する層。

- `task_struct` と `fd` から `struct file *` を引き、`f_op == &eventfd_fops` であることを
  確認した上で、`file->private_data` から `struct eventfd_ctx *` を得る。
- `struct eventfd_ctx` の基本フィールド（`count`、`flags`、`id`、`wqh`）を参照する。
- `wqh`（`wait_queue_head_t`）に連なる各 `wait_queue_entry_t` の起床関数ポインタ（`entry.func`）
  のカーネルシンボル名を解決して表示する。
- `fs/eventfd.c` のコアカンファレンス関数（カーネル側シグナル関数、読み出し関数、ファイル操作
  関数）にプローブを仕掛け、`EVENTFDCTX` が一致するイベントのスタックトレースを出力する。

### 第2層：ヒューリスティック拡張層（Extension / Heuristics）
コア層で得られた `wait_queue_entry_t.func` のシンボル名や `entry.private` の値に基づき、
既知のパターンについて人間にとってわかりやすい付加情報をデコードする層。
万が一カーネル側の内部構造が変わっても、コア層の動作（シンボル名の表示やスタックトレース採取）
を妨げてはならない。

- **標準的なタスク待機（`default_wake_function` / `autoremove_wake_function` / `woken_wake_function`）**:
  `entry.private` を `struct task_struct *` とみなして待機プロセスの `comm[pid]`（および
  指定時はカーネルスタックトレース）を表示する。
- **`poll` / `select` 経由の待機（`pollwake`）**:
  `fs/select.c` の `__pollwait()` では `entry.private` に `struct task_struct *` ではなく
  `struct poll_wqueues *pwq` が格納される。したがって `pwq->polling_task` から待機プロセスの
  `struct task_struct *` を取り出す。
- **`epoll` 経由の待機（`ep_poll_callback` 等）**:
  `container_of(entry, struct eppoll_entry, wait)` 等から `struct eventpoll *` を辿り、どの
  `epoll` インスタンスで監視されているか（可能であればその `epoll` fd を持つプロセス）を示す。
- **カーネルサブシステム固有の待機（`irqfd_wakeup`、`vhost_poll_wakeup`、`virqfd_wakeup` 等）**:
  まず確実に `entry.func` の関数名（例: `irqfd_wakeup`）を表示し、付加的な構造体メンバの
  デコード（`container_of` による詳細取得）はオプショナルな拡張として扱う。

---

## 3. CLI 仕様（MANページ相当）

### NAME
`eventfdtrace` - Linux の `eventfd` オブジェクトを検査・トレースする

### SYNOPSIS
```text
eventfdtrace help [SUBCOMMAND]
eventfdtrace list [-n|--noheading] [TARGET ...]
eventfdtrace waiters [-k|--stack-trace] [-n|--noheading] [TARGET ...]
eventfdtrace trace [-c COUNT|--count COUNT] [-k|--stack-trace]
                   [-K|--kernel-only | -U|--user-only]
                   [-e EVENT[,EVENT...]|--event EVENT[,EVENT...]]
                   [-q|--quiet | -v|--verbose]
                   [TARGET ...]
```

### ARGUMENTS
- `TARGET ...`:
  対象とする `eventfd`（空白区切りで複数指定可能）。以下のいずれかの形式：
  - `PID`: 指定プロセスのすべての `eventfd`（正の10進整数、例: `1119`）
  - `PID:FD`: 指定プロセスの特定の `eventfd`（例: `1119:7`）
  - `EVENTFDCTX`: カーネル内の `struct eventfd_ctx` のメモリアドレス（`0x` プレフィックス付きの
    16進整数、例: `0xffff8a1640331280`。`waiters` および `trace` で指定可能）
  複数指定した場合、それらすべてのターゲットの和集合が対象となる（例: `119 7 30:4` であれば
  PID 119 の全 eventfd、PID 7 の全 eventfd、および PID 30 の FD 4 をまとめて対象とする）。
- （ターゲット省略時）:
  ターゲット引数をすべて省略した場合、システム上の全プロセスの `eventfd` を対象とする。

### SUBCOMMANDS

#### `help [SUBCOMMAND]`
コマンド全体、または指定した `SUBCOMMAND` のヘルプメッセージを表示する。

#### `list [-n|--noheading] [TARGET ...]`
システム上（または指定された `TARGET ...`）が開いている `eventfd` の一覧を、
`COMMAND`, `PID`, `FD`, `ID`, `CONTEXT` の各カラムでヘッダ付きの表形式で表示する。
（`COMMAND` は左詰め、`PID`・`FD`・`ID` は右詰め数値、`CONTEXT` は 16進アドレス）。
（注: `lsfd` の JSON 出力と `drgn` によるアドレス解決を組み合わせて実現する）。

- `-n` / `--noheading`:
  表のヘッダ行の出力を抑制する。

#### `waiters [-k|--stack-trace] [-n|--noheading] [TARGET ...]`
指定された `TARGET ...` の `eventfd` のウェイトキュー（`ctx->wqh`）に登録されているすべての待機エントリ
（Waiters）を静的に検査し、`list` と揃えたヘッダ付きの表形式で表示する。
カラムは `COMMAND`, `PID`, `FD`, `ID`, `CONTEXT`, `FUNC`, `WAITER` の順で出力される。
- `COMMAND`, `PID`, `FD`, `ID`, `CONTEXT`:
  `list` と同じ幅・整列で対象 `eventfd` のオーナー情報を表示する（`EVENTFDCTX` を直接指定した
  場合は `COMMAND`, `PID`, `FD` が `-` となる）。
- `FUNC`:
  ウェイトキューに登録されている起床関数シンボル（`pollwake`, `ep_poll_callback`,
  `irqfd_wakeup`, `vhost_poll_wakeup` 等）。
- `WAITER`:
  タスクが直接待機している場合は `COMM[TID]`、カーネルコールバック等でタスクが紐付かない場合は
  `-` を表示する。
- `-k` / `--stack-trace`:
  待機しているタスクのカーネルスタックトレースを該当行の直下にインデントして併せて表示する。
- `-n` / `--noheading`:
  表のヘッダ行の出力を抑制する。

#### `trace [OPTIONS] [TARGET ...]`
指定された `TARGET ...`（省略時はシステム上の全 `eventfd`）に対するカーネル空間およびユーザ空間の
操作を動的にトレースし、イベント発生時の実行コンテキスト（`COMM[PID]`）、アクションの主体
（`kernel` または `user`）、操作種別（`read`, `write`, `poll`, `remove`）、および対応する
`[pid:... fd:...]` をリアルタイムに表示する。

- `-c COUNT` / `--count COUNT`:
  指定した回数（`COUNT` 回）のイベントを捕捉した時点で終了する。`0` を指定した場合は無制限に
  トレースを継続する（デフォルト: `1`）。
- `-k` / `--stack-trace`:
  各イベント発生時のスタックトレースを併せて表示する（`kernel` 側のイベントではカーネルスタック
  トレース、`user` 側のイベントではユーザ空間スタックトレースを表示する）。指定しない場合は
  スタックトレースを採取せず1行サマリのみを表示する。
- `-K` / `--kernel-only`:
  カーネル空間側の `eventfd` 操作（`eventfd_signal_mask`, `eventfd_ctx_do_read`,
  `eventfd_ctx_remove_wait_queue`）のみをトレース対象とする。
- `-U` / `--user-only`:
  ユーザ空間側の `eventfd` 操作（システムコール経由の `eventfd_read`, `eventfd_write`,
  `eventfd_poll`）のみをトレース対象とする（`-K` と排他）。
- `-e EVENT[,EVENT...]` / `--event EVENT[,EVENT...]`:
  トレースする操作種別をカンマ区切りで絞り込む。指定可能な値は `read`, `write`, `poll`,
  `remove`（デフォルト: すべて）。
- `-q` / `--quiet`:
  トレース開始時の `Tracing ...` というステータスメッセージ（標準エラー出力）を抑止する。
- `-v` / `--verbose`:
  準備完了したすべてのターゲットについて `Tracing 0x... (pid: ..., fd: ...)` を個別に標準エラー
  出力へ表示する（デフォルトではターゲット数によらず `Tracing N targets` と1回だけ表示する）。

### 典型的な使用例（Workflow）

```shell
# 1. 調査対象プロセス（例: qemu-kvm, PID 3417406）のすべての eventfd で何が起きているか
#    FD を指定せずにプロセス単位で俯瞰する（スタックトレースなし・1行表示）
# eventfdtrace trace -c 10 3417406
# eventfdtrace waiters 3417406

# 2. 特にカーネル側で動いている eventfd（vhost や irqfd/ioeventfd 等）だけに絞って
#    プロセス内の全 eventfd から探索する
# eventfdtrace trace -K -c 10 3417406

# 3. 見つかった特定の (PID, FD)（例: fd 48）に絞ってスタックトレース付きで詳細に観察する
# eventfdtrace trace -K -k -c 5 3417406 48

# 4. さらに read イベント（irqfd_wakeup 側）だけに絞ってスタックトレースを見る
# eventfdtrace trace -K -k -e read -c 2 3417406 48
```

---

## 4. 実装の構成要素とカーネル内部の対応付け（AI向け技術仕様）

`eventfdtrace` は現在 Python 3 で記述されており、以下の2つの基盤ライブラリを使用している：

1. **静的検査・アドレス解決 (`drgn`)**:
   稼働中のカーネル（`/proc/kcore` + debuginfo）から型情報とシンボル情報を読み取り、安全に
   カーネルデータ構造を辿る。
2. **動的トレーシング (`bcc` / eBPF、または代替バックエンド)**:
   `kprobe` を用いて対象関数をフックし、カーネル空間またはユーザ空間のスタックトレースを採取する。

### 4.1. `(PID, FD)` から `EVENTFDCTX` への解決 (`resolve`)
- カーネル内の対応処理: `fs/eventfd.c` の `eventfd_fget()` / `eventfd_ctx_fileget()` 相当。
- `drgn` での手順:
  1. `task = find_task(prog, pid)` で `struct task_struct *` を取得。
  2. `fobj = fget(task, fd)` で `struct file *` を取得。
  3. `fobj.f_op == prog.variable('eventfd_fops').address_of_()` を検証。
  4. `fobj.private_data` を `struct eventfd_ctx *` にキャストし、そのアドレス値を返す。

### 4.2. ウェイトキューの検査 (`waiters`)
- カーネル内の対応構造: `struct eventfd_ctx` の `wait_queue_head_t wqh`（`fs/eventfd.c`）。
- 注意点:
  `drgn.helpers.linux.wait.waitqueue_for_each_task(wqh)` は `entry.private` を無条件に
  `struct task_struct *` にキャストするため、`entry.private` が `NULL` になる `irqfd_wakeup`、
  `vhost_poll_wakeup`、`ep_poll_callback` 等を見落としてしまう。
- 正しい走査手順:
  `waitqueue_for_each_entry(wqh.address_of_())` を用いて各 `wait_queue_entry_t` を走査し、
  まず `entry.func` のシンボル名（`prog.symbol(entry.func)`）を確認した上で、関数に応じた
  ヒューリスティック処理を行う。

### 4.3. カーネル空間トレース (`ktrace`) のフックポイント
`fs/eventfd.c` において第1引数に `struct eventfd_ctx *ctx` を取る以下の関数をフックする：

| 操作種別 | フック対象関数（現行カーネル） | 備考・歴史的変遷 |
| :--- | :--- | :--- |
| `'w'` (write/signal) | `eventfd_signal_mask` | Linux 6.8 以前は `eventfd_signal` が実体関数だった（後述） |
| `'r'` (read) | `eventfd_ctx_do_read` | `irqfd_wakeup` や `virqfd_wakeup` 等、外部モジュールから呼ばれる（注: 同ファイル内の `eventfd_read` からはインライン展開されるため、ユーザ空間の `read(2)` は `utrace` 側で捕捉される） |
| `'R'` (remove) | `eventfd_ctx_remove_wait_queue` | `irqfd_shutdown` 等でウェイトキューを外す際に呼ばれる |

### 4.4. ユーザ空間トレース (`utrace`) のフックポイント
`fs/eventfd.c` の `eventfd_fops`（`struct file_operations`）に登録されている関数をフックする：

| 操作種別 | フック対象関数 | `struct eventfd_ctx *` の取り出し方 |
| :--- | :--- | :--- |
| `'r'` (read) | `eventfd_read` | 第1引数 `struct kiocb *iocb` $\rightarrow$ `iocb->ki_filp->private_data` |
| `'w'` (write) | `eventfd_write` | 第1引数 `struct file *file` $\rightarrow$ `file->private_data` |
| `'p'` (poll) | `eventfd_poll` | 第1引数 `struct file *file` $\rightarrow$ `file->private_data` |

---

## 5. 将来ツールが動作しない環境で作業するAIへの指示（診断・修復プレイブック）

ターゲット環境で `eventfdtrace` がエラーを起こした場合、AIエージェントは以下の手順に従って
実行環境のカーネルを調査し、ツールを修正すること。

### ステップ1: 実行環境のカーネル情報とソース／ヘッダの所在を確認する
1. `uname -r` で稼働中のカーネルバージョンを確認する。
2. 以下のパスから対応するカーネルヘッダ・debuginfo ソースを探す：
   - `/usr/src/debug/kernel-*/linux-*/fs/eventfd.c`
   - `/usr/src/kernels/$(uname -r)/include/linux/eventfd.h`
   - `/sys/kernel/btf/vmlinux`（BTF が利用可能か）
   - `/proc/kallsyms` または `bpftrace -l 'kprobe:*eventfd*'`（実際にフック可能なシンボル名）

### ステップ2: よくある故障パターンと対処法を確認する

#### パターンA: BCC (Clang) がカーネルヘッダのインクルード時にコンパイルエラーを起こす
- **症状例**:
  Linux 6.14 / 7.x 以降のカーネルヘッダ（例: Fedora 44）で、`#include <linux/fs.h>` などを
  読み込んだ際に以下のようなエラーが発生する：
  ```text
  include/linux/fs.h:2431:2: warning: declaration does not declare anything
   2431 |         struct __filename_head;
  include/linux/fs.h:2435:15: error: static assertion failed due to requirement
   'sizeof(struct filename) % 64 == 0'
  ```
- **原因**:
  近年の Linux カーネルは `-fms-extensions`（タグ名のみの無名構造体フィールド拡張）を有効に
  してビルドされているが、BCC が内部で呼び出す Clang にはデフォルトで `-fms-extensions` が
  渡されないため、構造体サイズがずれて `static_assert` に引っかかる。
- **対処法**:
  1. `BPF(text=bpf_program, cflags=["-fms-extensions"])` のように `cflags` を渡す。
  2. あるいは、BPF プログラム内で巨大なカーネルヘッダ（`<linux/fs.h>` 等）を直接 `#include`
     するのを避け、必要な最小限の構造体定義や `drgn` から取得したオフセット、もしくは BTF を
     用いる。実際、`ktrace` では `struct eventfd_ctx *` は単なるポインタ比較にしか使わないため、
     前方宣言 `struct eventfd_ctx;` だけで足りる。

#### パターンB: カーネルのバージョン違いによりフック対象のシンボルが存在しない／インライン化されている
- **症状例**:
  `RuntimeError: Symbol b'eventfd_signal_mask' not found` または `eventfd_ctx_do_read` が
  見つからない。
- **原因と確認方法**:
  ターゲット環境の `fs/eventfd.c` と `include/linux/eventfd.h`（または `/proc/kallsyms`）を
  確認する。
  - **Linux 6.8 以降**: `eventfd_signal()` は `include/linux/eventfd.h` 内の `static inline`
    関数となり、実体は `void eventfd_signal_mask(struct eventfd_ctx *ctx, __poll_t mask)` に
    なっている。
  - **Linux 6.7 以前（RHEL 8 / RHEL 9 等を含む）**: `eventfd_signal` が `fs/eventfd.c` で
    エクスポートされた実体関数である（さらに古くは第2引数 `__u64 n` を取っていた時期と、1引数に
    なった時期があるが、どちらも第1引数 `arg0` は `struct eventfd_ctx *ctx` である）。
  - **`eventfd_read` のシグネチャ**: 古いカーネルでは `.read`（第1引数が `struct file *`）、
    新しいカーネルでは `.read_iter`（第1引数が `struct kiocb *`）となっている。
- **対処法**:
  `BPF.get_kprobe_functions()`（または `drgn` のシンボル検索 `prog.symbol()` / `prog.func()`）
  を使って、実行中のカーネルに存在するシンボルと引数型を動的に選択する。

#### パターンC: `-c COUNT`（イベント回数指定）のカウントずれ
- **注意点**:
  スタックトレースの各フレームをループで出力する中で `self.count -= 1` してしまうと、
  「イベント回数」ではなく「スタックフレーム数」で減算されてしまう。また、1回の `perf_buffer_poll()`
  で複数イベントが届く場合もあるため、1イベントの出力完了ごとに `self.count -= 1` し、上限に
  達したら以降のコールバック出力を抑止してループを抜けるように実装すること。

#### パターンD: BCC 自体が環境で扱いにくい場合のバックエンド切り替え
- もしターゲット環境で `python3-bcc` の Clang/LLVM 依存が壊れている場合は、`drgn` で解決した
  `EVENTFDCTX` アドレスを `bpftrace` または `systemtap` (`stap`) のワンライナー／スクリプトに
  埋め込んでサブプロセス実行する方式に切り替えてもよい。CLI 仕様（第3節）さえ守られていれば、
  内部のトレーサ実装は柔軟に差し替えてよい。

---

## 6. テストスイートによる動作確認

カーネル更新への追従や実装の書き換えを行った後は、`tests/test_eventfdtrace.py` を実行して
すべてのサブコマンドが期待通りに動作することを検証する。

```shell
# 非 root（CLI 引数パース・ヘルプの検証のみ）
make check

# root（list / waiters / trace の実カーネル統合テスト込み）
sudo make check
```

テストスイートは Python 標準の `unittest` のみに依存し、テストプロセス自身で `os.eventfd()`、
`select.poll()`、`select.epoll()`、および `/dev/kvm`（利用可能な場合）の `KVM_IRQFD` を
生成して `list`・`waiters`・`trace`（ユーザ空間およびカーネル空間のスタックトレースを含む）を
決定論的に検証する。
