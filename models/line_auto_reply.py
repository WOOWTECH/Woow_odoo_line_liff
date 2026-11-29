# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import ValidationError
import logging
import re

_logger = logging.getLogger(__name__)

# Bound the explored states of stdlib re, including all search start offsets.
# Only single-character atoms may be repeated; no lookarounds, backreferences
# or repeated groups. This also rejects polynomial sequential-quantifier DoS.
# Keep this bound shared with the webhook's input slice.
MAX_REGEX_PATTERN_LENGTH = 200
MAX_REGEX_MATCH_TEXT = 500
MAX_REGEX_WORK = 1_000_000

try:
    from re import _parser as regex_parser, _constants as regex_ops
except ImportError:  # Python 3.10 in supported Odoo 18 deployments
    import sre_parse as regex_parser
    import sre_constants as regex_ops


def _regex_bound(nodes):
    """Return (paths, work) per start offset for the accepted regex subset.

    Concatenation multiplies choices, alternation adds choices. A repetition
    of a single consuming atom has at most min(max_count, input_length)+1
    choices. Rejecting repeated compound expressions makes this bound finite
    without evaluating a user pattern against adversarial text.
    """
    paths, work = 1, 0
    atoms = {regex_ops.LITERAL, regex_ops.NOT_LITERAL, regex_ops.ANY,
             regex_ops.IN, regex_ops.CATEGORY}
    for op, value in nodes:
        if op in atoms or op == regex_ops.AT:
            choices, cost = 1, 1
        elif op == regex_ops.SUBPATTERN:
            choices, cost = _regex_bound(value[-1])
        elif op == regex_ops.BRANCH:
            bounds = [_regex_bound(branch) for branch in value[1]]
            choices = sum(item[0] for item in bounds)
            cost = 1 + sum(item[1] for item in bounds)
        elif op in (regex_ops.MAX_REPEAT, regex_ops.MIN_REPEAT):
            minimum, maximum, child = value
            if len(child) != 1 or child[0][0] not in atoms:
                raise ValueError('Repeated groups are not supported')
            if minimum > MAX_REGEX_MATCH_TEXT:
                raise ValueError('Repeat exceeds the input limit')
            maximum = min(maximum, MAX_REGEX_MATCH_TEXT)
            choices = maximum - minimum + 1
            cost = maximum + 1
        else:
            raise ValueError('Unsupported regex operation')
        work += paths * cost
        paths *= choices
        if max(paths, work) * (MAX_REGEX_MATCH_TEXT + 1) > MAX_REGEX_WORK:
            raise ValueError('Regex exceeds the bounded work budget')
    return paths, work


def _validate_regex_pattern(pattern):
    """Return an error string or None, without executing the expression."""
    if not pattern:
        return '正規表達式不可為空'
    if len(pattern) > MAX_REGEX_PATTERN_LENGTH:
        return f'正規表達式過長（超過 {MAX_REGEX_PATTERN_LENGTH} 字元）'
    try:
        parsed = regex_parser.parse(pattern, re.IGNORECASE)
        _regex_bound(parsed)
        re.compile(pattern, re.IGNORECASE)
    except (re.error, ValueError, OverflowError, RecursionError):
        return '正規表達式無效或超過安全工作量上限；請簡化量詞或改用包含／完全比對'
    return None


class LineAutoReply(models.Model):
    _name = 'line.auto.reply'
    _description = 'LINE 關鍵字自動回覆'
    _order = 'sequence, id'

    config_id = fields.Many2one(
        'line.liff.config', string='LINE 設定檔',
        ondelete='set null',
        help='指定設定檔專用規則（留空=全域規則）')
    name = fields.Char('名稱', required=True)
    keyword = fields.Char('關鍵字', required=True, help='比對的關鍵字或正規表達式')
    match_type = fields.Selection([
        ('contains', '包含'),
        ('exact', '完全比對'),
        ('regex', '正規表達式'),
    ], string='比對方式', default='contains', required=True)
    response_text = fields.Text(
        '回覆文字', required=True,
        help='可用佔位符：{shop_name}, {shop_phone}, {shop_address}, {shop_hours}',
    )
    active = fields.Boolean('啟用', default=True)
    sequence = fields.Integer('優先順序', default=10, help='數字越小優先度越高')

    @api.constrains('keyword', 'match_type')
    def _check_regex_keyword(self):
        for rec in self:
            if rec.match_type != 'regex':
                continue
            error = _validate_regex_pattern(rec.keyword)
            if error:
                raise ValidationError(error)

    def _is_safe_regex(self):
        """給 webhook 在比對前再檢查一次，跳過存檔限制生效前就存在的舊資料。"""
        self.ensure_one()
        return _validate_regex_pattern(self.keyword) is None
