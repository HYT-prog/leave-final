# -*- coding: utf-8 -*-
"""
课题组内部请假审批系统（Flask + SQLite 精简版）

设计原则：
- 单文件应用 + 少量模板，20~30 人内部使用，部署只需 Python 环境；
- 首次启动自动建表、创建默认管理员、写入默认额度；
- 密码使用 Werkzeug 的哈希存储，绝不明文落库；
- 所有写操作带 CSRF 校验，登录态用 Flask 签名会话（默认 12 小时）；
- 额度口径：剩余 = 总额度 - 已同意天数 - 待审核天数，防止重复占用。
"""
import os
import re
import secrets
from datetime import date, datetime, timedelta
from functools import wraps

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   send_from_directory, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

import config
import db as database

USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,20}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def create_app(test_config=None):
    # 平铺结构：模板直接放项目根目录，静态文件只暴露 style.css / app.js
    app = Flask(__name__, instance_relative_config=True, template_folder=".", static_folder=None)
    app.config.from_mapping(
        SECRET_KEY=config.SECRET_KEY,
        DATABASE=os.path.join(app.root_path, config.DATABASE),
        INVITE_CODE=config.INVITE_CODE,
        DEFAULT_ADMIN_USERNAME=config.DEFAULT_ADMIN_USERNAME,
        DEFAULT_ADMIN_PASSWORD=config.DEFAULT_ADMIN_PASSWORD,
        DEFAULT_ADMIN_NAME=config.DEFAULT_ADMIN_NAME,
        LEAVE_TYPES=config.LEAVE_TYPES,
        PERIODS=config.PERIODS,
        DEFAULT_QUOTAS=config.DEFAULT_QUOTAS,
        MIN_PASSWORD_LENGTH=config.MIN_PASSWORD_LENGTH,
        MAX_BATCH_ROWS=config.MAX_BATCH_ROWS,
        PAGE_SIZE=config.PAGE_SIZE,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    )
    if test_config:
        app.config.update(test_config)

    os.makedirs(app.instance_path, exist_ok=True)
    if not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = _load_or_create_secret(app)
    database.init_app(app)

    _register_routes(app)

    @app.get("/static/<path:filename>", endpoint="static")
    def static_file(filename):
        if filename not in ("style.css", "app.js"):
            abort(404)
        return send_from_directory(app.root_path, filename)

    app.jinja_env.filters["sclass"] = lambda status: {
        "待审核": "pending", "已同意": "approved", "已驳回": "rejected",
    }.get(status, "pending")
    return app


def _load_or_create_secret(app):
    """未在 config 指定 SECRET_KEY 时，生成一次并保存，保证重启后会话不失效。"""
    path = os.path.join(app.instance_path, "secret_key")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    value = secrets.token_hex(32)
    with open(path, "w", encoding="utf-8") as f:
        f.write(value)
    os.chmod(path, 0o600)
    return value


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def calc_days(start, end, period):
    """全天=1 天/自然日；上午/下午=0.5 天/自然日；周末与节假日照常计入。"""
    span = (end - start).days + 1
    if period == "全天":
        return float(span)
    return 0.5 * span


def quota_summary(db, user_id):
    """返回该成员 5 类假期的总额度、已同意、待审核、剩余。"""
    result = {}
    for leave_type in config.LEAVE_TYPES:
        total = db.execute(
            "SELECT total_days FROM quotas WHERE user_id=? AND leave_type=?",
            (user_id, leave_type),
        ).fetchone()
        total = float(total["total_days"]) if total else 0.0
        approved = db.execute(
            "SELECT COALESCE(SUM(days), 0) AS d FROM leaves "
            "WHERE user_id=? AND leave_type=? AND status='已同意'",
            (user_id, leave_type),
        ).fetchone()["d"]
        pending = db.execute(
            "SELECT COALESCE(SUM(days), 0) AS d FROM leaves "
            "WHERE user_id=? AND leave_type=? AND status='待审核'",
            (user_id, leave_type),
        ).fetchone()["d"]
        result[leave_type] = {
            "total": round(float(total), 2),
            "approved": round(float(approved), 2),
            "pending": round(float(pending), 2),
            "remaining": round(float(total) - float(approved) - float(pending), 2),
        }
    return result


def _register_routes(app):
    # ---------- 登录态与 CSRF ----------
    PUBLIC_ENDPOINTS = {"auth.login", "auth.register", "static", "health"}

    @app.before_request
    def load_user_and_check_csrf():
        g.user = None
        if "user_id" in session:
            g.user = database.get_db().execute(
                "SELECT id, username, display_name, is_admin FROM users WHERE id=?",
                (session["user_id"],),
            ).fetchone()
            if g.user is None:  # 用户已被删除
                session.clear()

        if request.endpoint and request.endpoint not in PUBLIC_ENDPOINTS and g.user is None:
            return redirect(url_for("auth.login", next=request.path))

        if request.method == "POST":
            token = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token", "")
            if not token or not secrets.compare_digest(token, session.get("csrf", "")):
                abort(400, "页面已过期，请刷新后重试")

    @app.context_processor
    def inject_globals():
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(16)

        def page_url(target_page):
            params = request.args.to_dict()
            params["page"] = target_page
            return url_for("records", **params)

        return {
            "page_url": page_url,
            "csrf_token": session["csrf"],
            "leave_types": config.LEAVE_TYPES,
            "periods": config.PERIODS,
            "current_user": g.get("user"),
            "today": date.today().isoformat(),
        }

    @app.get("/healthz")
    def health():
        return {"ok": True}

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    def handle_error(err):
        code = getattr(err, "code", 400)
        messages = {
            400: "请求有误，请刷新页面后重试",
            403: "没有权限执行这个操作",
            404: "页面或记录不存在",
        }
        message = getattr(err, "description", "") or messages.get(code, "出错了")
        return render_template("error.html", code=code, message=message), code

    def login_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if g.user is None:
                return redirect(url_for("auth.login", next=request.path))
            return view(*args, **kwargs)
        return wrapped

    def admin_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if g.user is None:
                return redirect(url_for("auth.login", next=request.path))
            if not g.user["is_admin"]:
                abort(403)
            return view(*args, **kwargs)
        return wrapped

    def add_log(action, detail=""):
        if g.user is None:
            return
        database.get_db().execute(
            "INSERT INTO logs(actor_id, actor_name, action, detail, created_at) VALUES (?, ?, ?, ?, ?)",
            (g.user["id"], g.user["display_name"], action, detail, now_str()),
        )

    # ---------- 注册 / 登录 / 退出 ----------
    @app.route("/login", methods=("GET", "POST"), endpoint="auth.login")
    def login():
        if g.user:
            return redirect(url_for("index"))
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            row = database.get_db().execute(
                "SELECT * FROM users WHERE username=?", (username,)
            ).fetchone()
            if row is None or not check_password_hash(row["password_hash"], password):
                flash("账号或密码不正确，请重新输入", "err")
                return render_template("login.html"), 400
            session.clear()
            session.permanent = True
            session["user_id"] = row["id"]
            session["csrf"] = secrets.token_hex(16)
            return redirect(url_for("index"))
        return render_template("login.html")

    @app.route("/register", methods=("GET", "POST"), endpoint="auth.register")
    def register():
        if g.user:
            return redirect(url_for("index"))
        invite_code = _setting("invite_code", config.INVITE_CODE)
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            display_name = request.form.get("display_name", "").strip()
            password = request.form.get("password", "")
            invite = request.form.get("invite_code", "").strip()

            error = None
            if not USERNAME_RE.match(username):
                error = "账号需为 3–20 位字母、数字或下划线"
            elif not (1 <= len(display_name) <= 20):
                error = "姓名请填写 1–20 个字"
            elif len(password) < config.MIN_PASSWORD_LENGTH:
                error = "密码至少 %d 位" % config.MIN_PASSWORD_LENGTH
            elif invite != invite_code:
                error = "邀请暗语不正确，请向管理员确认最新暗语"
            elif database.get_db().execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
                error = "该账号已被使用，请换一个"

            if error:
                flash(error, "err")
                return render_template("register.html", invite_hint=None, form=request.form), 400

            db = database.get_db()
            now = now_str()
            cur = db.execute(
                "INSERT INTO users(username, display_name, password_hash, is_admin, created_at) "
                "VALUES (?, ?, ?, 0, ?)",
                (username, display_name, generate_password_hash(password), now),
            )
            user_id = cur.lastrowid
            for leave_type, days in config.DEFAULT_QUOTAS.items():
                db.execute("INSERT INTO quotas(user_id, leave_type, total_days) VALUES (?, ?, ?)",
                           (user_id, leave_type, float(days)))
            db.execute(
                "INSERT INTO logs(actor_id, actor_name, action, detail, created_at) VALUES (?, ?, ?, ?, ?)",
                (user_id, display_name, "新用户注册", "账号 %s 通过邀请暗语注册" % username, now),
            )
            db.commit()
            session.clear()
            session.permanent = True
            session["user_id"] = user_id
            session["csrf"] = secrets.token_hex(16)
            flash("注册成功，已加入课题组请假系统，默认额度已发放", "ok")
            return redirect(url_for("index"))
        return render_template("register.html", invite_hint=None, form={})

    @app.post("/logout", endpoint="auth.logout")
    def logout():
        session.clear()
        flash("已退出登录", "ok")
        return redirect(url_for("auth.login"))

    @app.get("/account", endpoint="account")
    @login_required
    def account():
        return render_template("account.html")

    @app.post("/account/password", endpoint="account.password")
    @login_required
    def change_password():
        old = request.form.get("old_password", "")
        new = request.form.get("new_password", "")
        db = database.get_db()
        row = db.execute("SELECT password_hash FROM users WHERE id=?", (g.user["id"],)).fetchone()
        if not check_password_hash(row["password_hash"], old):
            flash("原密码不正确", "err")
            return redirect(url_for("account"))
        if len(new) < config.MIN_PASSWORD_LENGTH:
            flash("新密码至少 %d 位" % config.MIN_PASSWORD_LENGTH, "err")
            return redirect(url_for("account"))
        db.execute("UPDATE users SET password_hash=? WHERE id=?",
                   (generate_password_hash(new), g.user["id"]))
        add_log("修改密码", "成员 %s 修改了自己的登录密码" % g.user["username"])
        db.commit()
        flash("密码已更新，请用新密码重新登录", "ok")
        session.clear()
        return redirect(url_for("auth.login"))

    # ---------- 首页 / 我的额度 ----------
    @app.get("/")
    @login_required
    def index():
        db = database.get_db()
        summary = quota_summary(db, g.user["id"])
        mine = db.execute(
            "SELECT * FROM leaves WHERE user_id=? ORDER BY id DESC LIMIT 5", (g.user["id"],)
        ).fetchall()
        pending_total = db.execute(
            "SELECT COUNT(*) AS n FROM leaves WHERE user_id=? AND status='待审核'", (g.user["id"],)
        ).fetchone()["n"]
        return render_template("index.html", summary=summary, mine=mine, pending_total=pending_total)

    # ---------- 提交请假（支持批量） ----------
    @app.route("/apply", methods=("GET", "POST"), endpoint="apply")
    @login_required
    def apply():
        db = database.get_db()
        summary = quota_summary(db, g.user["id"])
        if request.method == "POST":
            starts = request.form.getlist("start_date")
            ends = request.form.getlist("end_date")
            periods = request.form.getlist("period")
            types = request.form.getlist("leave_type")
            reasons = request.form.getlist("reason")

            if not starts:
                flash("请至少填写一条请假记录", "err")
                return render_template("apply.html", summary=summary, rows=[]), 400
            if len(starts) > config.MAX_BATCH_ROWS:
                flash("一次最多提交 %d 条记录" % config.MAX_BATCH_ROWS, "err")
                return render_template("apply.html", summary=summary, rows=[]), 400

            parsed = []
            batch = {}
            error = None
            for i in range(len(starts)):
                try:
                    s = _parse_date(starts[i])
                    e = _parse_date(ends[i])
                except ValueError:
                    error = "第 %d 条：日期格式应为 YYYY-MM-DD" % (i + 1)
                    break
                period = periods[i] if i < len(periods) else ""
                leave_type = types[i] if i < len(types) else ""
                if period not in config.PERIODS:
                    error = "第 %d 条：请选择全天/上午/下午" % (i + 1)
                    break
                if leave_type not in config.LEAVE_TYPES:
                    error = "第 %d 条：请选择请假类型" % (i + 1)
                    break
                if e < s:
                    error = "第 %d 条：结束日期不能早于开始日期" % (i + 1)
                    break
                if (e - s).days > 365:
                    error = "第 %d 条：单条最长 365 天" % (i + 1)
                    break
                days = calc_days(s, e, period)
                if days > 365:
                    error = "第 %d 条：折算天数超过 365 天" % (i + 1)
                    break
                reason = (reasons[i] if i < len(reasons) else "").strip()[:100]
                parsed.append((leave_type, s, e, period, days, reason))
                batch[leave_type] = batch.get(leave_type, 0.0) + days

            if error is None:
                for leave_type, need in batch.items():
                    if summary[leave_type]["remaining"] + 1e-9 < need:
                        error = ("「%s」额度不足：本批需要 %.1f 天，当前可申请 %.1f 天"
                                 "（总额度 %.1f，已同意 %.1f，待审核 %.1f）"
                                 % (leave_type, need, summary[leave_type]["remaining"],
                                    summary[leave_type]["total"], summary[leave_type]["approved"],
                                    summary[leave_type]["pending"]))
                        break

            if error:
                flash(error, "err")
                # 回填用户填写的内容，避免重填
                rows = [{
                    "start_date": starts[i] if i < len(starts) else "",
                    "end_date": ends[i] if i < len(ends) else "",
                    "period": periods[i] if i < len(periods) else "全天",
                    "leave_type": types[i] if i < len(types) else "",
                    "reason": reasons[i] if i < len(reasons) else "",
                } for i in range(len(starts))]
                return render_template("apply.html", summary=summary, rows=rows), 400

            now = now_str()
            for leave_type, s, e, period, days, reason in parsed:
                db.execute(
                    "INSERT INTO leaves(user_id, leave_type, start_date, end_date, period, days, reason, status, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, '待审核', ?)",
                    (g.user["id"], leave_type, s.isoformat(), e.isoformat(), period, days, reason, now),
                )
            add_log("提交请假", "共 %d 条，合计 %.1f 天（%s）" % (
                len(parsed), sum(x[4] for x in parsed),
                "、".join("%s %.1f 天" % (t, d) for t, d in batch.items()),
            ))
            db.commit()
            flash("提交成功：%d 条请假已送审，等待管理员审核" % len(parsed), "ok")
            return redirect(url_for("records"))

        return render_template("apply.html", summary=summary, rows=[])

    # ---------- 全部请假记录 ----------
    @app.get("/records", endpoint="records")
    @login_required
    def records():
        db = database.get_db()
        args = request.args
        page = max(int(args.get("page", 1) or 1), 1)
        size = config.PAGE_SIZE
        where = []
        params = []
        if args.get("status") in ("待审核", "已同意", "已驳回"):
            where.append("l.status=?")
            params.append(args["status"])
        if args.get("type") in config.LEAVE_TYPES:
            where.append("l.leave_type=?")
            params.append(args["type"])
        if args.get("member", "").isdigit():
            where.append("l.user_id=?")
            params.append(int(args["member"]))
        q = (args.get("q") or "").strip()
        if q:
            where.append("(u.display_name LIKE ? OR l.reason LIKE ?)")
            params.extend(["%" + q + "%", "%" + q + "%"])
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        total = db.execute(
            "SELECT COUNT(*) AS n FROM leaves l JOIN users u ON u.id=l.user_id " + clause, params
        ).fetchone()["n"]
        rows = db.execute(
            "SELECT l.*, u.display_name, r.display_name AS reviewer_name "
            "FROM leaves l JOIN users u ON u.id=l.user_id "
            "LEFT JOIN users r ON r.id=l.reviewer_id " + clause +
            " ORDER BY l.id DESC LIMIT ? OFFSET ?",
            params + [size, (page - 1) * size],
        ).fetchall()
        members = db.execute("SELECT id, display_name FROM users ORDER BY id").fetchall()
        return render_template("records.html", rows=rows, members=members, total=total,
                               page=page, size=size, args=args)

    # ---------- 管理员：审批中心 ----------
    @app.get("/admin/approvals", endpoint="approvals")
    @admin_required
    def approvals():
        db = database.get_db()
        rows = db.execute(
            "SELECT l.*, u.display_name FROM leaves l JOIN users u ON u.id=l.user_id "
            "WHERE l.status='待审核' ORDER BY l.id ASC"
        ).fetchall()
        done = db.execute(
            "SELECT l.*, u.display_name, r.display_name AS reviewer_name "
            "FROM leaves l JOIN users u ON u.id=l.user_id LEFT JOIN users r ON r.id=l.reviewer_id "
            "WHERE l.status<>'待审核' ORDER BY l.id DESC LIMIT 20"
        ).fetchall()
        return render_template("approvals.html", rows=rows, done=done)

    @app.post("/admin/approvals/<int:leave_id>", endpoint="review")
    @admin_required
    def review(leave_id):
        decision = request.form.get("decision")
        note = request.form.get("note", "").strip()[:100]
        if decision not in ("approve", "reject"):
            abort(400, "审核操作无效")
        db = database.get_db()
        row = db.execute("SELECT * FROM leaves WHERE id=?", (leave_id,)).fetchone()
        if row is None:
            abort(404)
        if row["status"] != "待审核":
            flash("该申请已处理过，请刷新后再看", "err")
            return redirect(url_for("approvals"))
        status = "已同意" if decision == "approve" else "已驳回"
        db.execute(
            "UPDATE leaves SET status=?, reviewer_id=?, reviewed_at=?, review_note=? WHERE id=?",
            (status, g.user["id"], now_str(), note, leave_id),
        )
        add_log("审核请假", "申请 #%d（%s %.1f 天）→ %s" % (
            leave_id, row["leave_type"], row["days"], status))
        db.commit()
        flash("已同意该申请，额度已扣减" if decision == "approve" else "已驳回该申请，额度未扣减", "ok")
        return redirect(url_for("approvals"))

    # ---------- 管理员：成员管理 ----------
    @app.get("/admin/members", endpoint="members")
    @admin_required
    def members():
        db = database.get_db()
        rows = db.execute("SELECT * FROM users ORDER BY id").fetchall()
        return render_template("members.html", rows=rows)

    @app.post("/admin/members", endpoint="member_add")
    @admin_required
    def member_add():
        username = request.form.get("username", "").strip()
        display_name = request.form.get("display_name", "").strip()
        password = request.form.get("password", "")
        if not USERNAME_RE.match(username):
            flash("账号需为 3–20 位字母、数字或下划线", "err")
            return redirect(url_for("members"))
        if not (1 <= len(display_name) <= 20):
            flash("姓名请填写 1–20 个字", "err")
            return redirect(url_for("members"))
        if len(password) < config.MIN_PASSWORD_LENGTH:
            flash("密码至少 %d 位" % config.MIN_PASSWORD_LENGTH, "err")
            return redirect(url_for("members"))
        db = database.get_db()
        if db.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
            flash("该账号已存在", "err")
            return redirect(url_for("members"))
        now = now_str()
        cur = db.execute(
            "INSERT INTO users(username, display_name, password_hash, is_admin, created_at) VALUES (?, ?, ?, 0, ?)",
            (username, display_name, generate_password_hash(password), now),
        )
        uid = cur.lastrowid
        for leave_type, days in config.DEFAULT_QUOTAS.items():
            db.execute("INSERT INTO quotas(user_id, leave_type, total_days) VALUES (?, ?, ?)",
                       (uid, leave_type, float(days)))
        db.execute(
            "INSERT INTO logs(actor_id, actor_name, action, detail, created_at) VALUES (?, ?, ?, ?, ?)",
            (g.user["id"], g.user["display_name"], "新增成员",
             "管理员创建账号 %s（%s）" % (username, display_name), now),
        )
        db.commit()
        flash("成员「%s」已创建，默认额度已发放" % display_name, "ok")
        return redirect(url_for("members"))

    @app.post("/admin/members/<int:user_id>/role", endpoint="member_role")
    @admin_required
    def member_role(user_id):
        action = request.form.get("action")
        if action not in ("promote", "demote"):
            abort(400, "操作无效")
        db = database.get_db()
        target = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if target is None:
            abort(404)
        if action == "demote" and target["is_admin"]:
            admin_count = db.execute("SELECT COUNT(*) AS n FROM users WHERE is_admin=1").fetchone()["n"]
            if admin_count <= 1:
                flash("至少需要保留一名管理员，不能取消最后一名管理员", "err")
                return redirect(url_for("members"))
        new_value = 1 if action == "promote" else 0
        db.execute("UPDATE users SET is_admin=? WHERE id=?", (new_value, user_id))
        add_log("调整权限", "%s %s 的管理员权限" % (
            "授予" if new_value else "取消", target["display_name"]))
        db.commit()
        flash("已%s「%s」的管理员权限" % ("授予" if new_value else "取消", target["display_name"]), "ok")
        return redirect(url_for("members"))

    # ---------- 管理员：额度总表与设置总额度 ----------
    @app.get("/admin/quotas", endpoint="quotas")
    @admin_required
    def quotas():
        db = database.get_db()
        users = db.execute("SELECT id, display_name, username FROM users ORDER BY id").fetchall()
        table = []
        for u in users:
            table.append({"user": u, "summary": quota_summary(db, u["id"])})
        return render_template("quotas.html", table=table)

    @app.post("/admin/quotas", endpoint="quota_set")
    @admin_required
    def quota_set():
        try:
            user_id = int(request.form.get("user_id", ""))
            total = float(request.form.get("total_days", ""))
        except ValueError:
            flash("请填写正确的成员和总额度", "err")
            return redirect(url_for("quotas"))
        leave_type = request.form.get("leave_type", "")
        if leave_type not in config.LEAVE_TYPES:
            flash("请假类型无效", "err")
            return redirect(url_for("quotas"))
        if total < 0 or total > 365 or abs(total * 2 - round(total * 2)) > 1e-9:
            flash("总额度需在 0–365 天之间，且为 0.5 的倍数", "err")
            return redirect(url_for("quotas"))
        db = database.get_db()
        target = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if target is None:
            flash("成员不存在", "err")
            return redirect(url_for("quotas"))

        approved = float(db.execute(
            "SELECT COALESCE(SUM(days), 0) AS d FROM leaves "
            "WHERE user_id=? AND leave_type=? AND status='已同意'",
            (user_id, leave_type)).fetchone()["d"])
        pending = float(db.execute(
            "SELECT COALESCE(SUM(days), 0) AS d FROM leaves "
            "WHERE user_id=? AND leave_type=? AND status='待审核'",
            (user_id, leave_type)).fetchone()["d"])
        occupied = approved + pending
        if total < occupied - 1e-9:
            flash("总额度不能低于已占用 %.1f 天（已同意 %.1f + 待审核 %.1f）"
                  % (occupied, approved, pending), "err")
            return redirect(url_for("quotas"))

        row = db.execute("SELECT total_days FROM quotas WHERE user_id=? AND leave_type=?",
                         (user_id, leave_type)).fetchone()
        old_total = float(row["total_days"]) if row else 0.0
        if row is None:
            db.execute("INSERT INTO quotas(user_id, leave_type, total_days) VALUES (?, ?, ?)",
                       (user_id, leave_type, total))
        else:
            db.execute("UPDATE quotas SET total_days=? WHERE user_id=? AND leave_type=?",
                       (total, user_id, leave_type))
        add_log("调整额度", "将 %s 的「%s」总额度由 %.1f 天改为 %.1f 天"
                % (target["display_name"], leave_type, old_total, total))
        db.commit()
        flash("已将「%s」的「%s」总额度设为 %.1f 天" % (target["display_name"], leave_type, total), "ok")
        return redirect(url_for("quotas"))

    # ---------- 管理员：邀请暗语与日志 ----------
    @app.get("/admin/settings", endpoint="settings")
    @admin_required
    def settings():
        return render_template("settings.html", invite_code=_setting("invite_code", config.INVITE_CODE))

    @app.post("/admin/settings/invite", endpoint="invite_update")
    @admin_required
    def invite_update():
        new_code = request.form.get("invite_code", "").strip()
        if not (4 <= len(new_code) <= 40):
            flash("邀请暗语长度需为 4–40 个字符", "err")
            return redirect(url_for("settings"))
        db = database.get_db()
        old = _setting("invite_code", "")
        db.execute("UPDATE settings SET value=? WHERE key='invite_code'", (new_code,))
        add_log("修改邀请暗语", "暗语已更新（旧暗语停止生效，已注册成员不受影响）")
        db.commit()
        flash("邀请暗语已更新，请通过安全渠道通知新成员", "ok")
        return redirect(url_for("settings"))

    @app.get("/admin/logs", endpoint="logs")
    @admin_required
    def logs():
        db = database.get_db()
        rows = db.execute("SELECT * FROM logs ORDER BY id DESC LIMIT 200").fetchall()
        return render_template("logs.html", rows=rows)


def _setting(key, default=""):
    row = database.get_db().execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def _parse_date(text):
    text = (text or "").strip()
    if not DATE_RE.match(text):
        raise ValueError("bad date")
    return date.fromisoformat(text)


if __name__ == "__main__":
    # 直接运行时才创建应用，避免被测试/工具 import 时就在项目里生成数据库
    application = create_app()
    application.run(host=config.HOST, port=config.PORT, debug=False)
