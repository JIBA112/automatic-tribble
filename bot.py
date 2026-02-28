# -*- coding: utf-8 -*-
import json
import os
import random
import re
import sqlite3
import time
from datetime import datetime
from decimal import Decimal, InvalidOperation

import requests

from config import CONFIG
from okaypay import OkayPay


# ------------------ 基础 ------------------
BOT_TOKEN = CONFIG["bot_token"]
TG_API = f"https://api.telegram.org/bot{BOT_TOKEN}/"

DB_PATH = CONFIG["db_path"]
OFFSET_PATH = CONFIG["offset_path"]

okpay = OkayPay(CONFIG["okpay_id"], CONFIG["okpay_token"])


def now_str() -> str:
    # SQLite datetime() 比较友好格式
    return datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")


def get_conn():
    conn = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)  # autocommit mode
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


def init_db(conn: sqlite3.Connection):
    conn.execute("""
    CREATE TABLE IF NOT EXISTS users (
        tg_id INTEGER PRIMARY KEY,
        username TEXT,
        first_name TEXT,
        balance_micro INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """)
    conn.execute("""
    CREATE TABLE IF NOT EXISTS recharge_orders (
        unique_id TEXT PRIMARY KEY,
        tg_id INTEGER NOT NULL,
        amount_micro INTEGER NOT NULL,
        order_id TEXT,
        pay_url TEXT,
        status INTEGER NOT NULL DEFAULT 0,
        credited INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        paid_at TEXT
    )
    """)
    conn.execute("""
    CREATE TABLE IF NOT EXISTS consume_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tg_id INTEGER NOT NULL,
        amount_micro INTEGER NOT NULL,
        biz_type TEXT NOT NULL,
        detail TEXT,
        created_at TEXT NOT NULL
    )
    """)


# ------------------ Telegram API ------------------
def tg_api(method: str, params: dict | None = None, timeout=35):
    try:
        r = requests.post(TG_API + method, data=params or {}, timeout=timeout)
        try:
            return r.json()
        except Exception:
            return {"ok": False, "raw": r.text}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def send_message(chat_id: int, text: str, markup: dict | None = None):
    params = {
        "chat_id": chat_id,
        "text": text
    }
    if markup is not None:
        params["reply_markup"] = json.dumps(markup, ensure_ascii=False)
    tg_api("sendMessage", params)


def answer_callback_query(cb_id: str, text: str = ""):
    tg_api("answerCallbackQuery", {
        "callback_query_id": cb_id,
        "text": text
    })


# ------------------ 工具 ------------------
def get_offset(path: str) -> int:
    if not os.path.exists(path):
        return 0
    try:
        return int(open(path, "r", encoding="utf-8").read().strip() or "0")
    except Exception:
        return 0


def set_offset(path: str, offset: int):
    with open(path, "w", encoding="utf-8") as f:
        f.write(str(offset))


def usdt_to_micro(amount: str) -> int:
    amount = amount.strip()
    if not re.match(r"^\d+(\.\d{1,6})?$", amount):
        raise ValueError("金额格式错误")
    try:
        v = Decimal(amount)
    except InvalidOperation:
        raise ValueError("金额格式错误")
    micro = int(v * Decimal("1000000"))
    return micro


def micro_to_usdt(micro: int) -> str:
    v = Decimal(micro) / Decimal("1000000")
    s = format(v, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s


def upsert_user(conn: sqlite3.Connection, from_user: dict):
    tg_id = int(from_user["id"])
    username = from_user.get("username", "")
    first_name = from_user.get("first_name", "")
    now = now_str()

    row = conn.execute("SELECT tg_id FROM users WHERE tg_id=?", (tg_id,)).fetchone()
    if row:
        conn.execute(
            "UPDATE users SET username=?, first_name=?, updated_at=? WHERE tg_id=?",
            (username, first_name, now, tg_id)
        )
    else:
        conn.execute(
            "INSERT INTO users(tg_id, username, first_name, balance_micro, created_at, updated_at) VALUES(?,?,?,?,?,?)",
            (tg_id, username, first_name, 0, now, now)
        )


def get_user(conn: sqlite3.Connection, tg_id: int):
    return conn.execute("SELECT * FROM users WHERE tg_id=?", (tg_id,)).fetchone()


def welcome_text():
    return "您好,这里是文全Bot @AiWenQuan_Bot 充值请输入/cz [金额] 12USDT起充\n使用/info查询余额"


def welcome_keyboard():
    return {
        "inline_keyboard": [
            [{"text": "文全-6USDT", "callback_data": "wq_entry"}]
        ]
    }


# ------------------ 业务 ------------------
def handle_message(conn: sqlite3.Connection, msg: dict):
    if "text" not in msg or "from" not in msg or "chat" not in msg:
        return

    text = msg["text"].strip()
    chat_id = int(msg["chat"]["id"])
    from_user = msg["from"]
    tg_id = int(from_user["id"])

    upsert_user(conn, from_user)

    # /start
    if re.match(r"^/start\b", text, re.I):
        send_message(chat_id, welcome_text(), welcome_keyboard())
        return

    # /info
    if re.match(r"^/info\b", text, re.I):
        u = get_user(conn, tg_id)
        bal = micro_to_usdt(int(u["balance_micro"]))
        nick = f'@{u["username"]}' if u["username"] else (u["first_name"] or "无")
        send_message(chat_id, f"账户余额: {bal} USDT\nTGID: {tg_id}\nTG昵称: {nick}")
        return

    # /cz [金额]
    m = re.match(r"^/cz\s+([0-9]+(?:\.[0-9]{1,6})?)$", text, re.I)
    if m:
        amount_str = m.group(1)
        amount_num = float(amount_str)

        if amount_num < 12 or amount_num > 10000:
            send_message(chat_id, "请至少充值12USDT")
            return

        amount_micro = usdt_to_micro(amount_str)
        unique_id = f"CZ_{tg_id}_{int(time.time())}_{random.randint(1000,9999)}"

        conn.execute(
            "INSERT INTO recharge_orders(unique_id, tg_id, amount_micro, created_at) VALUES(?,?,?,?)",
            (unique_id, tg_id, amount_micro, now_str())
        )

        ret = okpay.pay_link({
            "unique_id": unique_id,
            "name": "TG充值",
            "amount": amount_str,
            "coin": "USDT",
        })

        pay_url = (((ret or {}).get("data") or {}).get("pay_url")) or ""
        order_id = (((ret or {}).get("data") or {}).get("order_id")) or ""

        if not pay_url:
            send_message(chat_id, "创建充值失败，请稍后重试")
            return

        conn.execute(
            "UPDATE recharge_orders SET order_id=?, pay_url=? WHERE unique_id=?",
            (order_id, pay_url, unique_id)
        )
        send_message(chat_id, f"请点击支付链接完成充值：\n{pay_url}\n\n金额: {amount_str} USDT")
        return

    if re.match(r"^/cz\b", text, re.I):
        send_message(chat_id, "用法：/cz [金额]\n示例：/cz 12")
        return

    # /wq [姓名] [身份证]
    m2 = re.match(r"^/wq\s+(\S+)\s+(\S+)$", text, re.U)
    if m2:
        name = m2.group(1)
        id_card = m2.group(2)
        cost = 6 * 1000000

        try:
            conn.execute("BEGIN IMMEDIATE")
            u = get_user(conn, tg_id)
            bal = int(u["balance_micro"])

            if bal < cost:
                conn.execute("ROLLBACK")
                send_message(chat_id, "余额不足,请充值")
                return

            new_bal = bal - cost
            conn.execute(
                "UPDATE users SET balance_micro=?, updated_at=? WHERE tg_id=?",
                (new_bal, now_str(), tg_id)
            )
            conn.execute(
                "INSERT INTO consume_logs(tg_id, amount_micro, biz_type, detail, created_at) VALUES(?,?,?,?,?)",
                (tg_id, cost, "wq", json.dumps({"name": name, "idcard": id_card}, ensure_ascii=False), now_str())
            )
            conn.execute("COMMIT")
            send_message(chat_id, f"已扣除6USDT\n文全信息: {name} {id_card}")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            send_message(chat_id, "系统繁忙，请稍后重试")
        return


def handle_callback(cb: dict):
    cb_id = cb.get("id", "")
    data = cb.get("data", "")
    chat_id = (((cb.get("message") or {}).get("chat") or {}).get("id"))

    if not chat_id:
        return

    if data == "wq_entry":
        answer_callback_query(cb_id, "请按格式发送")
        send_message(int(chat_id), "文全-/wq [姓名] [身份证]")


def poll_deposit_status(conn: sqlite3.Connection):
    orders = conn.execute("""
        SELECT * FROM recharge_orders
        WHERE credited=0
          AND datetime(created_at) >= datetime('now','-7 day')
        ORDER BY created_at ASC
        LIMIT 30
    """).fetchall()

    for o in orders:
        unique_id = o["unique_id"]
        ret = okpay.check_deposit({"unique_id": unique_id})
        status = int((((ret or {}).get("data") or {}).get("status", -1)))

        if status != 1:
            continue

        # 幂等入账
        try:
            conn.execute("BEGIN IMMEDIATE")
            latest = conn.execute(
                "SELECT * FROM recharge_orders WHERE unique_id=?",
                (unique_id,)
            ).fetchone()

            if (latest is None) or int(latest["credited"]) == 1:
                conn.execute("COMMIT")
                continue

            tg_id = int(latest["tg_id"])
            amount_micro = int(latest["amount_micro"])

            conn.execute(
                "UPDATE users SET balance_micro=balance_micro+?, updated_at=? WHERE tg_id=?",
                (amount_micro, now_str(), tg_id)
            )
            conn.execute(
                "UPDATE recharge_orders SET status=1, credited=1, paid_at=? WHERE unique_id=?",
                (now_str(), unique_id)
            )
            conn.execute("COMMIT")

            send_message(tg_id, f"充值到账 {micro_to_usdt(amount_micro)} USDT，已加到余额。")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass


# ------------------ 主循环 ------------------
def main():
    conn = get_conn()
    init_db(conn)

    print("Bot started...")

    last_deposit_poll = 0

    while True:
        offset = get_offset(OFFSET_PATH)

        updates = tg_api("getUpdates", {
            "offset": offset,
            "timeout": 5,  # 5秒，保证充值轮询也能及时执行
            "allowed_updates": json.dumps(["message", "callback_query"], ensure_ascii=False),
        }, timeout=10)

        if updates.get("ok") and updates.get("result"):
            for u in updates["result"]:
                next_offset = int(u["update_id"]) + 1
                set_offset(OFFSET_PATH, next_offset)

                if "message" in u:
                    handle_message(conn, u["message"])
                elif "callback_query" in u:
                    handle_callback(u["callback_query"])

        if time.time() - last_deposit_poll >= 5:
            poll_deposit_status(conn)
            last_deposit_poll = time.time()

        time.sleep(0.2)


if __name__ == "__main__":
    main()