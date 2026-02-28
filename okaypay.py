# -*- coding: utf-8 -*-
import hashlib
from urllib.parse import urlencode, unquote

import requests


class OkayPay:
    def __init__(self, merchant_id: str, token: str):
        self.id = merchant_id
        self.token = token

        api_url = "https://api.okaypay.me/shop/"
        self.api_url_payLink = api_url + "payLink"
        self.api_url_transfer = api_url + "transfer"
        self.api_url_transaction_history = api_url + "TransactionHistory"
        self.api_url_checkDeposit = api_url + "checkDeposit"
        self.api_url_checkTransfer = api_url + "checkTransfer"
        self.api_url_balance = api_url + "balance"

    def _sign(self, data: dict) -> dict:
        d = dict(data or {})
        d["id"] = self.id

        # 过滤空值（保留0）
        d = {k: v for k, v in d.items() if v is not None and v != ""}
        d = dict(sorted(d.items(), key=lambda x: x[0]))

        query = urlencode(d)
        raw = unquote(query) + f"&token={self.token}"
        sign = hashlib.md5(raw.encode("utf-8")).hexdigest().upper()
        d["sign"] = sign
        return d

    def _post(self, url: str, data: dict):
        payload = self._sign(data)
        try:
            r = requests.post(url, data=payload, timeout=15)
            try:
                return r.json()
            except Exception:
                return {"ok": False, "raw": r.text}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def pay_link(self, data: dict):
        return self._post(self.api_url_payLink, data)

    def transfer(self, data: dict):
        return self._post(self.api_url_transfer, data)

    def shop_transaction_history(self, data: dict | None = None):
        return self._post(self.api_url_transaction_history, data or {})

    def check_deposit(self, data: dict):
        return self._post(self.api_url_checkDeposit, data)

    def check_transfer(self, data: dict):
        return self._post(self.api_url_checkTransfer, data)

    def balance(self, data: dict | None = None):
        return self._post(self.api_url_balance, data or {})
