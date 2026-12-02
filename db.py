# -*- coding: utf-8 -*-
"""数据库连接与自动初始化。使用 SQLite 数据库文件，无需安装任何数据库服务。"""
import os
import sqlite3
from datetime import datetime

import click
from flask import current_app, g
from werkzeug.security import generate_password_hash


def get_db():
    """取得当前请求的数据库连接（每个请求一个连接，请求结束自动关闭）。"""
    if "db" not in g:
        g.db = sqlite3.connect(
            current_app.config["DATABASE"],
            detect_types=sqlite3.PARSE_DECLTYPES,
        )
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")  # 打开外键约束
        g.db.execute("PRAGMA journal_mode = WAL")  # 读写并发更稳，崩溃后易恢复
    return g.db


def close_db(e=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    display_name  TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    is_admin      INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS quotas (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    leave_type TEXT NOT NULL,
    total_days REAL NOT NULL DEFAULT 0,
    UNIQUE (user_id, leave_type)
);

CREATE TABLE IF NOT EXISTS leaves (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL REFERENCES users(id),
    leave_type   TEXT NOT NULL,
    start_date   TEXT NOT NULL,
    end_date     TEXT NOT NULL,
    period       TEXT NOT NULL CHECK (period IN ('全天', '上午', '下午')),
    days         REAL NOT NULL,
    reason       TEXT,
    status       TEXT NOT NULL DEFAULT '待审核' CHECK (status IN ('待审核', '已同意', '已驳回')),
    created_at   TEXT NOT NULL,
    reviewer_id  INTEGER REFERENCES users(id),
    reviewed_at  TEXT,
    review_note  TEXT
);

CREATE INDEX IF NOT EXISTS idx_leaves_user ON leaves(user_id);
CREATE INDEX IF NOT EXISTS idx_leaves_status ON leaves(status);

CREATE TABLE IF NOT EXISTS logs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_id   INTEGER,
    actor_name TEXT,
    action     TEXT NOT NULL,
    detail     TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def init_db(app):
    """建表 + 写入初始数据（只在缺失时写入，不会覆盖已有数据）。"""
    os.makedirs(os.path.dirname(app.config["DATABASE"]) or ".", exist_ok=True)
    db = sqlite3.connect(app.config["DATABASE"])
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)

    # 邀请暗语：首次写入 config 的默认值，之后以后台修改为准
    if db.execute("SELECT 1 FROM settings WHERE key='invite_code'").fetchone() is None:
        db.execute("INSERT INTO settings(key, value) VALUES('invite_code', ?)",
                   (app.config["INVITE_CODE"],))

    # 默认管理员：仅当系统里一个用户都没有时创建
    user_count = db.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]
    if user_count == 0:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cur = db.execute(
            "INSERT INTO users(username, display_name, password_hash, is_admin, created_at) "
            "VALUES (?, ?, ?, 1, ?)",
            (app.config["DEFAULT_ADMIN_USERNAME"],
             app.config["DEFAULT_ADMIN_NAME"],
             generate_password_hash(app.config["DEFAULT_ADMIN_PASSWORD"]),
             now),
        )
        admin_id = cur.lastrowid
        for leave_type, days in app.config["DEFAULT_QUOTAS"].items():
            db.execute("INSERT INTO quotas(user_id, leave_type, total_days) VALUES (?, ?, ?)",
                       (admin_id, leave_type, float(days)))
        db.execute(
            "INSERT INTO logs(actor_id, actor_name, action, detail, created_at) VALUES (?, ?, ?, ?, ?)",
            (admin_id, app.config["DEFAULT_ADMIN_NAME"], "系统初始化",
             "创建默认管理员 %s，并写入默认额度" % app.config["DEFAULT_ADMIN_USERNAME"], now),
        )
    db.commit()
    db.close()


def init_app(app):
    app.teardown_appcontext(close_db)
    app.cli.add_command(init_db_command)
    init_db(app)


# 便于在命令行手动重建（不会清空数据）：flask --app app init-db
@click.command("init-db")
def init_db_command():
    init_db(current_app._get_current_object())
    click.echo("数据库已初始化（已有数据不会被清空）。")
