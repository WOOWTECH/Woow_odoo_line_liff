# -*- coding: utf-8 -*-
"""Shared test setup.

The module's source language is English; the Chinese that production sites show
comes from i18n/zh_TW.po. Tests that check that Chinese call ``use_zh_tw``.
"""

MODULE = 'woow_odoo_line_liff'


def use_zh_tw(env):
    """Make the test database a zh_TW site: language active, module terms loaded.

    Terms in Python code are read from the .po file directly; views, menus and
    field labels live in the database and must be loaded.
    """
    env['res.lang']._activate_lang('zh_TW')
    env['ir.module.module']._load_module_terms([MODULE], ['zh_TW'])
