# -*- coding: utf-8 -*-
# woow_odoo_line_liff/__manifest__.py
{
    'name': 'WOOW LINE Bridge',
    'version': '18.0.3.5.8',
    'category': 'Marketing',
    'summary': 'LINE LIFF integration: notifications, Rich Menu, LIFF redirect',
    'description': """
        WOOW LINE Bridge
        =================
        LINE LIFF integration module:
        - LIFF to portal automatic login redirect
        - LINE Flex Message notifications (neutral grayscale design)
        - Rich Menu management
        - Webhook event handling
        - Automatic push hook on mail.notification
    """,
    'author': 'WOOWTECH',
    'website': 'https://woowtech.io',
    'license': 'LGPL-3',
    'depends': [
        'woow_line_base',
        'portal',
        'mail',
    ],
    'external_dependencies': {
        'python': ['requests'],
    },
    'data': [
        # 1. 安全性
        'security/line_security.xml',
        'security/ir.model.access.csv',
        # 2. 資料
        'data/ir_config_parameter.xml',
        'data/line_auto_reply_data.xml',
        'data/line_flex_templates.xml',
        'data/mail_template.xml',
        'data/ir_cron.xml',
        # 3. 視圖
        'views/line_liff_config_views.xml',
        'views/line_logs_views.xml',
        'views/line_richmenu_views.xml',
        'views/line_user_views.xml',
        'views/res_partner_views.xml',
        'views/res_config_settings_views.xml',
        'views/line_news_views.xml',
        'views/line_auto_reply_views.xml',
        'views/line_audience_tag_views.xml',
        'views/line_insight_log_views.xml',
        'views/menus.xml',
        'views/portal_templates.xml',
        'views/liff_bind_confirm.xml',
    ],
    'assets': {
        'web.assets_frontend': [
            'woow_odoo_line_liff/static/src/js/liff_helper.js',
            'woow_odoo_line_liff/static/src/css/liff.css',
        ],
    },
    'post_init_hook': '_fix_empty_login',
    'application': True,
    'installable': True,
    'auto_install': False,
}
