# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools.translate import LazyTranslate
import logging
import re

_lt = LazyTranslate(__name__)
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
    """Return an error (lazy translation, see ``env._``) or None, without
    executing the expression."""
    if not pattern:
        return _lt('The regular expression cannot be empty')
    if len(pattern) > MAX_REGEX_PATTERN_LENGTH:
        return _lt('The regular expression is too long (more than %(max)s characters)',
                   max=MAX_REGEX_PATTERN_LENGTH)
    try:
        parsed = regex_parser.parse(pattern, re.IGNORECASE)
        _regex_bound(parsed)
        re.compile(pattern, re.IGNORECASE)
    except (re.error, ValueError, OverflowError, RecursionError):
        return _lt('The regular expression is invalid or exceeds the safe work limit; simplify '
                   'the quantifiers or use Contains / Exact Match instead')
    return None


class LineAutoReply(models.Model):
    _name = 'line.auto.reply'
    _description = 'LINE Keyword Auto Reply'
    _order = 'sequence, id'

    config_id = fields.Many2one(
        'line.liff.config', string='LINE Configuration',
        ondelete='set null',
        help='Rule reserved for this configuration (empty = global rule)')
    name = fields.Char('Name', required=True)
    keyword = fields.Char('Keyword', required=True, help='Keyword or regular expression to match')
    match_type = fields.Selection([
        ('contains', 'Contains'),
        ('exact', 'Exact Match'),
        ('regex', 'Regular Expression'),
    ], string='Match Type', default='contains', required=True)
    response_text = fields.Text(
        'Reply Text', required=True,
        help='Available placeholders: {shop_name}, {shop_phone}, {shop_address}, {shop_hours}',
    )
    active = fields.Boolean('Active', default=True)
    sequence = fields.Integer('Priority', default=10, help='Lower numbers have higher priority')

    @api.model
    def _seed_text(self, key):
        """Default rules (data/line_auto_reply_data.xml) in the site language.

        Keywords are what customers type and replies are what they read, so
        both follow the site language instead of the installing user's.
        Evaluated only when a rule is created: existing rules are the site
        owner's content and are never rewritten.
        """
        self = self.env['line.bridge']._with_message_lang(self)
        welcome = self.env._('Hello! Welcome to {shop_name}\nPlease feel free to ask us anything!')
        return {
            'booking': self.env._('booking'),
            'booking_reply': self.env._('Please tap "Book Now" in the menu below, or go directly to our booking page'),
            'phone': self.env._('phone'),
            'phone_reply': self.env._('{shop_name} phone: {shop_phone}'),
            'address': self.env._('address'),
            'address_reply': self.env._('{shop_name} address: {shop_address}'),
            'hours': self.env._('opening hours'),
            'hours_reply': self.env._('{shop_name} opening hours: {shop_hours}'),
            'hello_1': self.env._('hi there'),
            'hello_2': self.env._('hey there'),
            'welcome_reply': welcome,
        }[key]

    @api.constrains('keyword', 'match_type')
    def _check_regex_keyword(self):
        for rec in self:
            if rec.match_type != 'regex':
                continue
            error = _validate_regex_pattern(rec.keyword)
            if error:
                raise ValidationError(self.env._(error))

    def _is_safe_regex(self):
        """給 webhook 在比對前再檢查一次，跳過存檔限制生效前就存在的舊資料。"""
        self.ensure_one()
        return _validate_regex_pattern(self.keyword) is None
