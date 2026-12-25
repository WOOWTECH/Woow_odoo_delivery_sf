# -*- coding: utf-8 -*-
"""The module's own zh_TW.po as a translator with the signature of ``env._``.

Pure Python, like the tests that use it: they run under Odoo's runner and without any Odoo.
"""
import json
import pathlib
import re

_PO = pathlib.Path(__file__).resolve().parents[1] / "i18n" / "zh_TW.po"
_ENTRY = re.compile(r'msgid ((?:".*"\n)+)msgstr ((?:".*"\n?)+)')


def _unquote(block):
    return "".join(json.loads(line) for line in block.strip().split("\n"))


TERMS = {_unquote(source): _unquote(text)
         for source, text in _ENTRY.findall(_PO.read_text(encoding="utf-8")) if source != '""\n' or text}


def zh(source, *args, **kwargs):
    """The zh_TW text of ``source``; a term that is not in the .po fails the test."""
    text = TERMS[source]
    return text % (args or kwargs) if args or kwargs else text
