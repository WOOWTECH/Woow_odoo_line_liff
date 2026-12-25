# -*- coding: utf-8 -*-
# woow_odoo_line_liff/models/line_event_log.py
# LINE Webhook 事件記錄
# 純記錄表，不含業務邏輯，用於追蹤與除錯
import logging

from odoo import fields, models

_logger = logging.getLogger(__name__)


class LineEventLog(models.Model):
    """LINE Webhook 事件記錄

    記錄所有收到的 LINE Webhook 事件，包含原始 payload，
    方便追蹤與除錯。
    """
    _name = 'line.event.log'
    _description = 'LINE Event Log'
    _order = 'create_date desc'

    # ------------------------------------------------------------------
    # 關聯欄位
    # ------------------------------------------------------------------
    config_id = fields.Many2one(
        'line.liff.config', string='LINE Configuration',
        ondelete='set null', index=True)
    line_user_id = fields.Many2one(
        'line.user',
        string='LINE User',
        ondelete='set null',
        index=True,
        help='LINE user who triggered this event',
    )

    # ------------------------------------------------------------------
    # 事件分類
    # ------------------------------------------------------------------
    event_type = fields.Selection(
        selection=[
            ('follow', 'Follow'),
            ('unfollow', 'Unfollow'),
            ('message', 'Message'),
            ('postback', 'Postback'),
            ('join', 'Join Group'),
            ('leave', 'Leave Group'),
            ('memberJoined', 'Member Joined'),
            ('memberLeft', 'Member Left'),
            ('beacon', 'Beacon'),
            ('accountLink', 'Account Link'),
            ('things', 'IoT Device'),
            ('unsend', 'Unsend Message'),
            ('videoPlayComplete', 'Video Play Complete'),
            ('other', 'Other'),
        ],
        string='Event Type',
        index=True,
        help='LINE webhook event type',
    )
    message_type = fields.Selection(
        selection=[
            ('text', 'Text'),
            ('image', 'Image'),
            ('video', 'Video'),
            ('audio', 'Audio'),
            ('location', 'Location'),
            ('sticker', 'Sticker'),
            ('file', 'File'),
            ('other', 'Other'),
        ],
        string='Message Type',
        help='Message subtype when the event type is message',
    )

    # ------------------------------------------------------------------
    # 內容欄位
    # ------------------------------------------------------------------
    raw_payload = fields.Text(
        string='Raw Payload',
        help='Full JSON of the LINE webhook event',
    )
    text_content = fields.Char(
        string='Text Content',
        help='Text content when the message type is text',
    )

    # ------------------------------------------------------------------
    # 處理狀態
    # ------------------------------------------------------------------
    processed = fields.Boolean(
        string='Processed',
        default=False,
        help='Whether this event has been handled by the business logic',
    )
    error_msg = fields.Text(
        string='Error Message',
        help='Error raised while handling this event',
    )

    # ------------------------------------------------------------------
    # 時間（自動由 ORM 管理）
    # ------------------------------------------------------------------
    create_date = fields.Datetime(
        string='Created At',
        readonly=True,
    )
