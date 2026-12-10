PREFIX ?= /usr/local
BINDIR ?= $(PREFIX)/sbin
MANDIR ?= $(PREFIX)/share/man/man8

SCRIPT = eventfdtrace
MANPAGE = eventfdtrace.8
MANPAGE_SRC = eventfdtrace.8.md

GO_MD2MAN := $(shell command -v go-md2man 2>/dev/null)
PANDOC := $(shell command -v pandoc 2>/dev/null)

ifndef MD2MAN
  ifneq ($(GO_MD2MAN),)
    MD2MAN = go-md2man
  else ifneq ($(PANDOC),)
    MD2MAN = pandoc
  endif
endif

PYTHON ?= python3

.PHONY: all doc man check clean install

all: $(MANPAGE)

doc man: $(MANPAGE)

check:
	$(PYTHON) -m unittest discover -s tests -v

$(MANPAGE): $(MANPAGE_SRC)
ifeq ($(MD2MAN),go-md2man)
	go-md2man -in $< -out $@
else ifeq ($(MD2MAN),pandoc)
	sed '1{/^% /d;}' $< | pandoc -s -f markdown -t man \
		-M title=EVENTFDTRACE -M section=8 \
		-M header="System Manager's Manual" \
		-M footer="eventfdtrace" \
		-o $@
else
	$(error Neither go-md2man nor pandoc is installed; cannot generate $(MANPAGE))
endif

clean:
	rm -f $(MANPAGE)

install: $(SCRIPT) $(MANPAGE)
	install -d $(DESTDIR)$(BINDIR) $(DESTDIR)$(MANDIR)
	install -m 0755 $(SCRIPT) $(DESTDIR)$(BINDIR)/$(SCRIPT)
	install -m 0644 $(MANPAGE) $(DESTDIR)$(MANDIR)/$(MANPAGE)
