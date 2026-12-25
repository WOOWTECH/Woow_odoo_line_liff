# -*- coding: utf-8 -*-
# woow_odoo_line_liff/models/line_richmenu.py
# Rich Menu 管理 — 建立/上傳/綁定/刪除/Tab 切換
import base64
import json
import logging
import re
from functools import reduce

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools.translate import LazyTranslate

_lt = LazyTranslate(__name__)
_logger = logging.getLogger(__name__)


class LineRichMenu(models.Model):
    """LINE Rich Menu 管理"""
    _name = 'line.richmenu'
    _description = 'LINE Rich Menu'
    _order = 'sequence, id desc'

    config_id = fields.Many2one(
        'line.liff.config', string='LINE Configuration',
        ondelete='cascade',
        default=lambda self: self.env['line.liff.config']._get_default_config(),
        help='LINE configuration this Rich Menu belongs to')
    name = fields.Char('Name', required=True)
    sequence = fields.Integer('Sequence', default=10)
    chat_bar_text = fields.Char('Bottom Button Text', default=lambda self: self._default_chat_bar_text(),
        help='Text shown at the bottom of the chat room')
    size = fields.Selection([
        ('full', 'Large (2500×1686)'),
        ('compact', 'Small (2500×843)'),
    ], string='Size', default='full', required=True)
    selected = fields.Boolean('Open by Default', default=True,
        help='Whether the menu opens automatically when the user opens the chat room')
    image = fields.Binary('Menu Image', attachment=True)
    image_filename = fields.Char('Image Filename')

    # LINE 平台資料
    line_richmenu_id = fields.Char('LINE Rich Menu ID', readonly=True, copy=False)
    is_default = fields.Boolean('Default Menu', readonly=True, copy=False)
    state = fields.Selection([
        ('draft', 'Draft'),
        ('uploaded', 'Uploaded'),
        ('active', 'Enabled'),
        ('archived', 'Archived'),
    ], string='Status', default='draft', readonly=True, copy=False)

    # 觸按區域
    area_ids = fields.One2many('line.richmenu.area', 'richmenu_id', string='Tap Areas')
    # 別名（Tab 切換用）
    alias_ids = fields.One2many('line.richmenu.alias', 'richmenu_id', string='Aliases')

    # 統計
    linked_user_count = fields.Integer('Linked User Count', compute='_compute_linked_user_count')

    @api.depends('line_richmenu_id')
    def _compute_linked_user_count(self):
        for menu in self:
            menu.linked_user_count = self.env['line.user'].sudo().search_count([
                ('current_richmenu_id', '=', menu.id),
            ]) if menu.id else 0

    # ------------------------------------------------------------------
    # 業務方法
    # ------------------------------------------------------------------

    @api.model
    def _default_chat_bar_text(self):
        """Shown to customers in the LINE chat room: site language"""
        return self.env['line.bridge']._with_message_lang(self).env._('Menu')

    @api.constrains('size')
    def _check_areas_fit_the_size(self):
        """改選單尺寸（例如大改小）時，既有的每一格都要重新落在圖片內"""
        for menu in self:
            size = menu._get_size_dict()
            for area in menu.area_ids:
                error = area._bounds_error()
                if error:
                    raise ValidationError(self.env._(
                        'After changing the menu to %(width)s×%(height)s: %(error)s',
                        width=size['width'], height=size['height'], error=error))

    def _get_size_dict(self):
        if self.size == 'full':
            return {'width': 2500, 'height': 1686}
        return {'width': 2500, 'height': 843}

    def _build_menu_data(self):
        """組裝 LINE Rich Menu API 的 JSON body"""
        areas = []
        for area in self.area_ids:
            action = area._build_action()
            areas.append({
                'bounds': {
                    'x': area.x, 'y': area.y,
                    'width': area.width, 'height': area.height,
                },
                'action': action,
            })

        return {
            'size': self._get_size_dict(),
            'selected': self.selected,
            'name': self.name,
            'chatBarText': self.chat_bar_text or self._default_chat_bar_text(),
            'areas': areas,
        }

    # LINE details 裡 property 的欄位 → 操作者看得懂的名稱
    _LINE_FIELD_NAMES = {
        'action.uri': _lt('URL'), 'action.label': _lt('Label'), 'action.text': _lt('Message Text'),
        'action.data': _lt('Postback Data'), 'action.richMenuAliasId': _lt('Switch Target'),
        'action.clipboardText': _lt('Copy Text'), 'bounds.x': 'X', 'bounds.y': 'Y',
        'bounds.width': _lt('Width'), 'bounds.height': _lt('Height'),
    }

    def _line_error_message(self, status_code, body):
        """把 LINE 的錯誤回應轉成操作者看得懂的一句話。

        LINE 的 body 長這樣（2026-09-11 komibright 實測）：
          {"message": "The request body has 3 error(s)",
           "details": [{"message": "invalid uri", "property": "areas[5].action.uri"}, ...]}
        只顯示 message 的話看不出是哪一格、錯在哪；有 details 就把 areas[N]
        對回選單的第 N+1 格（與送出時的順序相同）逐項列出，保留 LINE 原文。
        """
        message, details = '', []
        if body:
            try:
                parsed = json.loads(body)
                message = parsed.get('message', '')
                details = parsed.get('details') or []
            except (ValueError, AttributeError, TypeError):
                message = body
        described = self._describe_line_details(details)
        text = reduce(self._join_details, described) if described else message
        if not text:
            return f'HTTP {status_code}'
        return self.env._('%(text)s (HTTP %(status)s)', text=text, status=status_code)

    def _join_details(self, first, second):
        return self.env._('%(first)s; %(second)s', first=first, second=second)

    def _join_reasons(self, first, second):
        return self.env._('%(first)s, %(second)s', first=first, second=second)

    def _describe_line_details(self, details):
        """details → ['第 6 格「聯絡我們」網址（action.uri）：invalid uri scheme、invalid uri', ...]"""
        grouped = {}
        for detail in details:
            if isinstance(detail, dict):
                grouped.setdefault(detail.get('property') or '', []).append(detail.get('message', ''))
        areas = self.area_ids
        described = []
        for prop, messages in grouped.items():
            match = re.fullmatch(r'areas\[(\d+)\]\.(.+)', prop)
            if match and int(match.group(1)) < len(areas):
                field = match.group(2)
                name = self._LINE_FIELD_NAMES.get(field, '')
                where = self.env._(
                    '%(area)s %(field)s (%(property)s)',
                    area=areas[int(match.group(1))]._position_label(),
                    field=name if isinstance(name, str) else self.env._(name), property=field)
            else:
                where = prop or self.env._('Menu')
            reasons = [m for m in messages if m]
            reasons = reduce(self._join_reasons, reasons) if reasons else ''
            described.append(self.env._('%(where)s: %(reasons)s', where=where, reasons=reasons))
        return described

    def _build_and_upload_to_line(self):
        """在 LINE 建立新選單並上傳圖片，回傳新的 richMenuId。

        H-7：不會動到 self 現有的 line_richmenu_id / state — 呼叫端決定新選單
        建好之後才切換過去，也才可以刪掉舊選單。失敗時清掉已建立的部份（若
        有），並拋出帶 LINE 實際錯誤訊息的 UserError。
        """
        if not self.area_ids:
            raise UserError(self.env._('Please define at least one tap area'))
        if not self.image:
            raise UserError(self.env._('Please upload the menu image'))

        api = self.env['line.api.service']

        # 建立
        menu_data = self._build_menu_data()
        richmenu_id, status_code, body = api.richmenu_create_ex(menu_data)
        if not richmenu_id:
            raise UserError(self.env._(
                'LINE refused to create the rich menu: %(error)s',
                error=self._line_error_message(status_code, body)))

        # 上傳圖片
        image_data = base64.b64decode(self.image)
        content_type = 'image/png'
        if self.image_filename and self.image_filename.lower().endswith(('.jpg', '.jpeg')):
            content_type = 'image/jpeg'

        ok, status_code, body = api.richmenu_upload_image_ex(richmenu_id, image_data, content_type)
        if not ok:
            # 清理已建立的 menu，不留半成品在 LINE 上
            api.richmenu_delete(richmenu_id)
            raise UserError(self.env._(
                'Image upload failed: %(error)s. The image must be a PNG or JPEG of 2500×1686 or '
                '2500×843, 1 MB at most.', error=self._line_error_message(status_code, body)))

        return richmenu_id

    def _upload_success_notification(self, richmenu_id):
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': 'Rich Menu',
                'message': self.env._('Created and uploaded to LINE (%(menu)s)', menu=richmenu_id),
                'type': 'success',
            },
        }

    def action_create_on_line(self):
        """建立 Rich Menu + 上傳圖片到 LINE"""
        self.check_access('write')
        self.ensure_one()
        richmenu_id = self._build_and_upload_to_line()
        self.write({
            'line_richmenu_id': richmenu_id,
            'state': 'uploaded',
        })
        _logger.info('Rich Menu created: %s → %s', self.name, richmenu_id)
        return self._upload_success_notification(richmenu_id)

    # 重新上傳時逐一查 LINE 的人數上限；超過就保留舊選單（見 action_reupload_to_line）
    _REUPLOAD_LOOKUP_LIMIT = 500

    def _tab_group(self):
        """以「切換 Rich Menu」按鈕互相連起來的整組選單（含 self）。

        A 的某一格切換到別名 X、X 指向 B，就把 A、B 視為同一組；沿著兩個方向
        一路展開。官方帳號的使用者在 LINE 上自己點分頁切換時，LINE 會把他個別
        綁到目標選單，Odoo 不會知道——所以重新上傳某一個分頁時，整組選單上的人
        都可能正停在這個分頁。
        """
        self.ensure_one()
        Menu = self.sudo().with_context(active_test=False)
        Alias = self.env['line.richmenu.alias'].sudo()
        group = Menu.browse(self.id)
        frontier = group
        while frontier:
            targets = frontier.area_ids.filtered(
                lambda a: a.action_type == 'richmenuswitch')
            alias_values = {a._get_action_value() for a in targets} - {''}
            forward = Alias.search([('alias_id', 'in', list(alias_values))]).richmenu_id
            own_aliases = frontier.alias_ids.mapped('alias_id')
            backward = Menu.search([
                ('area_ids.action_type', '=', 'richmenuswitch'),
                '|', ('area_ids.action_value', 'in', own_aliases),
                ('area_ids.action_richmenu_alias', 'in', own_aliases),
            ]) if own_aliases else Menu
            frontier = (forward | backward) - group
            group |= frontier
        return group

    def _reupload_candidates(self, group):
        """可能正停在 self 舊版上的 LINE 使用者。

        - Odoo 記錄綁在這一組任一選單上的人；
        - 這一組包含預設選單時，沒有個別綁定的人也可能從預設選單切過來。
        """
        LineUser = self.env['line.user'].sudo().with_context(active_test=False)
        base = [('is_follower', '=', True), ('line_user_id', '!=', False)]
        domain = base + [('current_richmenu_id', 'in', group.ids)]
        if any(group.mapped('is_default')):
            domain = base + ['|', ('current_richmenu_id', 'in', group.ids),
                             ('current_richmenu_id', '=', False)]
        return LineUser.search(domain)

    def action_reupload_to_line(self):
        """重新上傳 Rich Menu 到 LINE（先建好新的 → 改指別名 → 重新綁定用戶 → 才刪舊的）

        H-7：舊版先刪 LINE 上的選單再重建；重建失敗（tap area 不合法、圖片
        太大或比例不對）時 Odoo 會 rollback，但 LINE 上的刪除沒辦法復原——
        結果是所有好友都失去選單，Odoo 卻還顯示為啟用中。新順序：新選單建好
        （create → 上傳圖片 → 設預設/別名）才刪舊的；建立失敗就保留舊選單原
        封不動，並把 LINE 的實際錯誤訊息秀給使用者。

        2026-11-17（evergreen 幹部選單兩次掉回一般選單）：
        - 指向這個選單的別名要改指到新選單，否則分頁切換會切到已刪除的選單；
        - 使用者在 LINE 上自己點分頁切換，Odoo 的 current_richmenu_id 不會變。
          舊版只重新綁定 current_richmenu_id == self 的人，正停在這個分頁、
          但 Odoo 記在另一個分頁的人，舊選單一刪就掉回預設選單。現在整組分頁
          上的人都向 LINE 查一次實際綁定，綁在舊選單上的人全部重新綁定；
        - 任何一步沒有成功（別名、綁定、查不完），就不刪舊選單，留著讓使用者
          繼續有選單可用，並在通知裡說明。
        """
        self.check_access('write')
        self.ensure_one()
        api = self.env['line.api.service']

        old_richmenu_id = self.line_richmenu_id
        was_default = self.is_default
        group = self._tab_group()
        candidates = self._reupload_candidates(group) if old_richmenu_id else \
            self.env['line.user'].sudo().search([
                ('current_richmenu_id', '=', self.id), ('is_follower', '=', True),
                ('line_user_id', '!=', False)])
        lookup_complete = len(candidates) <= self._REUPLOAD_LOOKUP_LIMIT

        # 先建好新的；失敗會拋 UserError，這裡完全沒動到舊選單
        new_richmenu_id = self._build_and_upload_to_line()

        # 別名先改指到新選單；改不了就刪掉剛建的新選單，舊選單原封不動
        line_aliases = self.alias_ids.filtered('line_alias_id')
        for done, alias in enumerate(line_aliases):
            if not api.richmenu_update_alias(alias.alias_id, new_richmenu_id):
                for previous in line_aliases[:done]:
                    api.richmenu_update_alias(previous.alias_id, old_richmenu_id)
                api.richmenu_delete(new_richmenu_id)
                raise UserError(self.env._(
                    'Pointing the alias "%(alias)s" to the new menu failed. This re-upload was '
                    'cancelled and the old menu is unchanged.', alias=alias.alias_id))

        self.write({
            'line_richmenu_id': new_richmenu_id,
            'state': 'uploaded',
            'is_default': False,
        })

        # 如果之前是預設，自動重設為預設
        if was_default:
            self.action_set_as_default()

        # 找出實際停在舊選單上的人：Odoo 記在 self 的人一定要接回來；
        # 同一組其他分頁的人，向 LINE 查到綁在舊選單上才接回來
        to_relink = self.env['line.user']
        if old_richmenu_id and lookup_complete:
            for user in candidates:
                linked = api.richmenu_get_user_menu(user.line_user_id)
                if linked == old_richmenu_id or (
                        linked is None and user.current_richmenu_id == self):
                    to_relink |= user
        else:
            to_relink = candidates.filtered(lambda u: u.current_richmenu_id == self)

        relink_ok = True
        if to_relink:
            uids = to_relink.mapped('line_user_id')
            for i in range(0, len(uids), 500):
                if not api.richmenu_link_to_users(new_richmenu_id, uids[i:i + 500]):
                    relink_ok = False
            _logger.info(
                'Rich Menu reupload: re-linked %d users → %s (%s)',
                len(uids), self.name, 'ok' if relink_ok else 'partly failed')

        # 新選單已經生效、停在舊選單的人都接回來了，這時候才刪舊的
        kept_reason = None
        if not old_richmenu_id:
            pass
        elif not lookup_complete:
            kept_reason = self.env._(
                'more than %(limit)s people may be on this menu and they cannot be checked one by one',
                limit=self._REUPLOAD_LOOKUP_LIMIT)
        elif not relink_ok:
            kept_reason = self.env._('some users could not be linked again')
        if old_richmenu_id and not kept_reason:
            api.richmenu_delete(old_richmenu_id)
            _logger.info('Rich Menu old version deleted: %s', old_richmenu_id)
        if kept_reason:
            _logger.warning('Rich Menu reupload: old version %s kept (%s)', old_richmenu_id,
                            'too many users to look up' if not lookup_complete else 're-link failed')
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': 'Rich Menu',
                    'message': self.env._(
                        'The new menu was created and uploaded (%(new)s) and the aliases now point '
                        'to it. Because %(reason)s, the old menu on LINE (%(old)s) is kept for now, '
                        'so people still on the old menu keep a working menu.',
                        new=new_richmenu_id, reason=kept_reason, old=old_richmenu_id),
                    'type': 'warning',
                    'sticky': True,
                },
            }
        return self._upload_success_notification(new_richmenu_id)

    def action_set_as_default(self):
        """設為所有用戶的預設選單"""
        self.check_access('write')
        self.ensure_one()
        if not self.line_richmenu_id:
            raise UserError(self.env._('Please upload it to LINE first'))

        api = self.env['line.api.service']

        # LINE 成功前不可先改本地預設旗標；否則失敗時 Odoo 會顯示錯誤的
        # 預設選單，且 XML-RPC 呼叫端還可能收到 None。
        success = api.richmenu_set_default(self.line_richmenu_id)
        if not success:
            raise UserError(self.env._('Setting the default Rich Menu failed'))

        for other in self.search([('is_default', '=', True), ('id', '!=', self.id)]):
            other.write({'is_default': False, 'state': 'uploaded'})
        self.write({'is_default': True, 'state': 'active'})
        return True

    def action_clear_default(self):
        """取消預設；僅在 LINE 成功後同步本地狀態。"""
        self.check_access('write')
        self.ensure_one()
        api = self.env['line.api.service']
        if not api.richmenu_clear_default():
            raise UserError(self.env._('Unsetting the default Rich Menu failed'))
        self.write({'is_default': False, 'state': 'uploaded'})
        return True

    def action_link_to_users(self):
        """綁定到選定的 LINE 用戶（打開選擇視窗）"""
        self.check_access('write')
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Select the LINE users to link'),
            'res_model': 'line.user',
            'view_mode': 'list',
            'target': 'new',
            'context': {
                'default_current_richmenu_id': self.id,
                'richmenu_link_mode': True,
            },
        }

    def _delete_on_line_or_raise(self, richmenu_id):
        """刪除 LINE 上的 Rich Menu；200 或 404（已經不存在）視為成功。

        H-8：舊版把刪除結果丟掉，導致刪不掉的選單留在 LINE 上，佔掉
        1000 個選單的額度卻再也管不到。失敗時拋出 UserError，讓呼叫端保留
        記錄與其 LINE 連結不變。
        """
        api = self.env['line.api.service']
        ok, status_code, body = api.richmenu_delete_ex(richmenu_id)
        if ok or status_code == 404:
            return
        raise UserError(self.env._(
            'Deleting the LINE Rich Menu failed: %(error)s',
            error=self._line_error_message(status_code, body)))

    def action_archive(self):
        """從 LINE 刪除並封存；所有 LINE 步驟成功後才變更本地記錄。"""
        self.check_access('write')
        self.ensure_one()
        if self.line_richmenu_id:
            api = self.env['line.api.service']
            if self.is_default and not api.richmenu_clear_default():
                raise UserError(self.env._(
                    'Unsetting the default Rich Menu failed; the menu was not archived'))
            self._delete_on_line_or_raise(self.line_richmenu_id)
        self.write({
            'state': 'archived',
            'is_default': False,
            'line_richmenu_id': False,
        })
        return True

    def unlink(self):
        """刪除前先刪 LINE 上的選單；刪不掉就整批拒絕，記錄與其 LINE 連結不變

        H-8：管理員原本可以直接刪除記錄，LINE 上的選單完全沒被清掉。
        """
        self.check_access('unlink')
        for menu in self:
            if menu.line_richmenu_id:
                menu._delete_on_line_or_raise(menu.line_richmenu_id)
        return super().unlink()

    def action_preview(self):
        """綁定到管理員自己的 LINE 預覽"""
        self.check_access('write')
        self.ensure_one()
        if not self.line_richmenu_id:
            raise UserError(self.env._('Please upload it to LINE first'))
        # 取得管理員的 LINE User ID（從 ir.config_parameter）
        admin_uid = self.env['ir.config_parameter'].sudo().get_param(
            'woow_line_base.admin_line_user_id', '')
        if not admin_uid:
            raise UserError(self.env._('Please enter the LINE User ID of the administrator in the settings'))
        api = self.env['line.api.service']
        success = api.richmenu_link_to_user(self.line_richmenu_id, admin_uid)
        if success:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': 'Rich Menu',
                    'message': self.env._('Linked to your LINE account, please check it'),
                    'type': 'info',
                },
            }
        raise UserError(self.env._('Linking failed, please check that the LINE User ID is correct'))


class LineRichMenuArea(models.Model):
    """Rich Menu 觸按區域"""
    _name = 'line.richmenu.area'
    _description = 'Rich Menu Tap Area'
    _order = 'sequence'

    richmenu_id = fields.Many2one('line.richmenu', string='Rich Menu',
        required=True, ondelete='cascade')
    sequence = fields.Integer('Sequence', default=10)
    label = fields.Char('Label', help='Button name (for identification in the back office)')

    # 座標
    x = fields.Integer('X', required=True, default=0)
    y = fields.Integer('Y', required=True, default=0)
    width = fields.Integer('Width', required=True, default=833)
    height = fields.Integer('Height', required=True, default=843)

    # 動作
    action_type = fields.Selection([
        ('uri', 'Open URL'),
        ('liff_portal', 'Open Portal Page'),
        ('message', 'Send Message'),
        ('postback', 'Postback'),
        ('datetimepicker', 'Date Picker'),
        ('richmenuswitch', 'Switch Rich Menu'),
        ('clipboard', 'Copy Text'),
    ], string='Action Type', required=True, default='uri')

    # 統一值欄位：根據 action_type 填入對應內容
    action_value = fields.Char('Value', help=(
        'URL → full URL\n'
        'Portal → path such as /home, /book\n'
        'Message → text to send\n'
        'Postback → data string\n'
        'Date Picker → data string\n'
        'Switch Menu → target alias ID\n'
        'Copy Text → content to copy'
    ))
    action_mode = fields.Selection([
        ('date', 'Date'), ('time', 'Time'), ('datetime', 'Date and Time'),
    ], string='Mode', default='date')

    # 舊欄位保留供向下相容（新記錄統一用 action_value）
    action_portal_path = fields.Char('Portal Path (old)')
    action_uri = fields.Char('URL (old)')
    action_text = fields.Char('Message Text (old)')
    action_data = fields.Char('Postback Data (old)')
    action_richmenu_alias = fields.Char('Alias (old)')
    action_clipboard_text = fields.Char('Copy Text (old)')

    @api.constrains('x', 'y', 'width', 'height', 'richmenu_id')
    def _check_inside_the_menu(self):
        """每一格都要完整落在選單圖片內。

        LINE 的 API 不檢查這件事：超出圖片的格子照樣會被接受並上線，
        結果那一格客人點不到（2026-09-11 komibright 實測）。
        """
        for area in self:
            error = area._bounds_error()
            if error:
                raise ValidationError(error)

    def _bounds_error(self):
        """這一格超出選單範圍時回傳一句說明，否則回傳 None"""
        self.ensure_one()
        size = self.richmenu_id._get_size_dict()
        width, height = size['width'], size['height']
        name = self._position_label()
        if self.x < 0 or self.y < 0:
            return self.env._('%(area)s: the position cannot be negative (x %(x)s, y %(y)s)',
                              area=name, x=self.x, y=self.y)
        if self.width <= 0 or self.height <= 0:
            return self.env._('%(area)s: width and height must be greater than 0 '
                              '(width %(width)s, height %(height)s)',
                              area=name, width=self.width, height=self.height)
        if self.x + self.width > width:
            return self.env._('%(area)s is outside the menu: x %(x)s + width %(width)s = %(total)s, '
                              'menu width %(menu_width)s', area=name, x=self.x, width=self.width,
                              total=self.x + self.width, menu_width=width)
        if self.y + self.height > height:
            return self.env._('%(area)s is outside the menu: y %(y)s + height %(height)s = %(total)s, '
                              'menu height %(menu_height)s', area=name, y=self.y, height=self.height,
                              total=self.y + self.height, menu_height=height)
        return None

    def _position_label(self):
        """「第 N 格「標籤」」：N 是這一格在選單裡的順序，也是送給 LINE 的順序"""
        self.ensure_one()
        area_ids = self.richmenu_id.area_ids.ids
        position = (self.env._('Area %(number)s', number=area_ids.index(self.id) + 1)
                    if self.id in area_ids else self.env._('This area'))
        if not self.label:
            return position
        return self.env._('%(position)s "%(label)s"', position=position, label=self.label)

    def _get_action_value(self):
        """取得動作值（優先 action_value，向下相容舊欄位）"""
        if self.action_value:
            return self.action_value
        mapping = {
            'uri': self.action_uri,
            'liff_portal': self.action_portal_path,
            'message': self.action_text,
            'postback': self.action_data,
            'datetimepicker': self.action_data,
            'richmenuswitch': self.action_richmenu_alias,
            'clipboard': self.action_clipboard_text,
        }
        return mapping.get(self.action_type) or ''

    def _build_action(self):
        """組裝 LINE action object"""
        action = {'type': self.action_type}
        if self.label:
            action['label'] = self.label
        val = self._get_action_value()

        if self.action_type == 'uri':
            action['uri'] = val or '#'
        elif self.action_type == 'liff_portal':
            action['type'] = 'uri'
            path = (val or '').lstrip('/')
            ICP = self.env['ir.config_parameter'].sudo()
            liff_id = ICP.get_param('woow_odoo_line_liff.liff_id_member', '')
            if liff_id:
                action['uri'] = f'https://liff.line.me/{liff_id}/{path}'
            else:
                base_url = ICP.get_param('web.base.url', '')
                action['uri'] = f'{base_url}/liff/redirect/{path}'
        elif self.action_type == 'message':
            action['text'] = val or ''
        elif self.action_type == 'postback':
            action['data'] = val or ''
        elif self.action_type == 'datetimepicker':
            action['data'] = val or 'datetime_select'
            action['mode'] = self.action_mode or 'date'
        elif self.action_type == 'richmenuswitch':
            action['richMenuAliasId'] = val or ''
            action['data'] = 'switch_menu'
        elif self.action_type == 'clipboard':
            action['clipboardText'] = val or ''

        return action


class LineRichMenuAlias(models.Model):
    """Rich Menu 別名（Tab 切換用）"""
    _name = 'line.richmenu.alias'
    _description = 'Rich Menu Alias'

    alias_id = fields.Char('Alias ID', required=True, help='e.g. tab-home, tab-service')
    richmenu_id = fields.Many2one('line.richmenu', string='Rich Menu', required=True,
        ondelete='cascade', domain="[('line_richmenu_id', '!=', False)]")
    line_alias_id = fields.Char('LINE Alias ID', readonly=True)

    _sql_constraints = [
        ('alias_id_unique', 'UNIQUE(alias_id)', 'The alias ID must be unique'),
    ]

    def action_create_on_line(self):
        """建立/更新 Alias 到 LINE"""
        self.check_access('write')
        self.richmenu_id.check_access('write')
        self.ensure_one()
        if not self.richmenu_id.line_richmenu_id:
            raise UserError(self.env._('The related Rich Menu has not been uploaded to LINE yet'))

        api = self.env['line.api.service']
        if self.line_alias_id:
            success = api.richmenu_update_alias(self.alias_id, self.richmenu_id.line_richmenu_id)
        else:
            success = api.richmenu_create_alias(self.alias_id, self.richmenu_id.line_richmenu_id)

        if success:
            self.write({'line_alias_id': self.alias_id})
        else:
            raise UserError(self.env._('Creating/updating the alias failed'))
