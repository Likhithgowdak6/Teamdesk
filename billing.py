"""Stripe-hosted subscriptions. Teamdesk never collects card details."""
import hashlib
import hmac
import json
import os
import re
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request

import openwa_gateway
import saas
from teamdesk import Problem

LOCKS = [threading.Lock() for _ in range(32)]
TERMINAL = {"canceled", "incomplete_expired"}
EVENTS = {"checkout.session.completed", "checkout.session.async_payment_succeeded", "checkout.session.expired",
          "customer.subscription.created", "customer.subscription.updated", "customer.subscription.deleted",
          "invoice.paid", "invoice.payment_failed"}


def prices():
    return {name: value for name in ("starter", "team", "business")
            if re.fullmatch(r"price_[A-Za-z0-9_]+", value := os.getenv(f"STRIPE_PRICE_{name.upper()}", ""))}


def enabled():
    return bool(prices() and os.getenv("STRIPE_SECRET_KEY") and os.getenv("STRIPE_WEBHOOK_SECRET"))


def verify(raw, header):
    secret = os.getenv("STRIPE_WEBHOOK_SECRET", "")
    fields = [piece.strip().split("=", 1) for piece in header.split(",") if "=" in piece]
    timestamps = [value for key, value in fields if key == "t"]
    if not secret or len(timestamps) != 1 or not re.fullmatch(r"[0-9]{1,12}", timestamps[0]):
        return False
    if abs(int(time.time()) - int(timestamps[0])) > 300:
        return False
    expected = hmac.new(secret.encode(), timestamps[0].encode() + b"." + raw, hashlib.sha256).hexdigest()
    return any(key == "v1" and hmac.compare_digest(expected.encode(), value.encode()) for key, value in fields)


def request(path, values=None, idempotency_key=None):
    headers = {"Authorization": "Bearer " + os.environ["STRIPE_SECRET_KEY"],
               "Stripe-Version": "2025-06-30.basil"}
    body = None
    if values is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        body = urlencode(values).encode()
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    url = Request("https://api.stripe.com/v1/" + path, data=body, headers=headers)
    try:
        with openwa_gateway.OPENER.open(url, timeout=8) as response:
            raw = response.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise ValueError
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ValueError
        return result
    except (ValueError, OSError, HTTPError):
        raise Problem("Stripe could not complete the request. Try again shortly.", 502) from None


def account(company_id):
    with saas.registry() as db:
        return db.execute("SELECT * FROM billing WHERE company=?", (company_id,)).fetchone()


def lock(company_id):
    return LOCKS[int(company_id[:4], 16) % len(LOCKS)]


def hosted_url(result, hostname):
    url = result.get("url") or ""
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != hostname:
        raise Problem("Stripe returned an unexpected checkout link.", 502)
    return url


def checkout(company_id, plan):
    price = prices().get(plan) if isinstance(plan, str) else None
    if not enabled() or not price:
        raise Problem("This paid plan is unavailable.", 400)
    origin = os.environ["TEAMDESK_PUBLIC_ORIGIN"].rstrip("/")
    with lock(company_id):
        row = account(company_id)
        if row and row["subscription"] and row["status"] not in TERMINAL:
            raise Problem("Manage the existing subscription in the billing portal.", 409)
        if row and row["checkout"]:
            current = request("checkout/sessions/" + row["checkout"])
            if current.get("status") == "open":
                return hosted_url(current, "checkout.stripe.com")
            if current.get("status") == "complete" and not (row["subscription"] and row["status"] in TERMINAL):
                raise Problem("Payment is being confirmed. Refresh in a moment.", 409)
        attempt = row["checkout_attempt"] if row and not row["checkout"] and row["checkout_attempt"] else None
        if not attempt:
            import secrets
            attempt = secrets.token_hex(16) + ":" + plan
        attempt_plan = attempt.split(":")[1]
        price = prices().get(attempt_plan)
        if not price:
            raise Problem("The pending checkout price is unavailable. Contact support.", 409)
        with saas.registry(True) as db:
            db.execute("INSERT INTO billing(company,checkout_attempt) VALUES (?,?) ON CONFLICT(company) "
                       "DO UPDATE SET checkout=NULL,checkout_attempt=excluded.checkout_attempt", (company_id, attempt))
        values = {"mode":"subscription", "line_items[0][price]":price, "line_items[0][quantity]":1,
                  "client_reference_id":company_id, "subscription_data[metadata][teamdesk_company]": company_id,
                  "success_url":origin + "/#billing", "cancel_url":origin + "/#billing"}
        if row and row["customer"]:
            values["customer"] = row["customer"]
        result = request("checkout/sessions", values, "teamdesk:" + company_id + ":" + attempt)
        checkout_id = stripe_id(result.get("id"), "cs")
        with saas.registry(True) as db:
            db.execute("UPDATE billing SET checkout=?,checkout_attempt=NULL WHERE company=?", (checkout_id, company_id))
        return hosted_url(result, "checkout.stripe.com")


def portal(company_id):
    row = account(company_id)
    if not enabled() or not row or not row["customer"]:
        raise Problem("A billing account becomes available after checkout.", 409)
    result = request("billing_portal/sessions", {"customer":row["customer"],
                     "return_url":os.environ["TEAMDESK_PUBLIC_ORIGIN"].rstrip("/") + "/#billing"})
    return hosted_url(result, "billing.stripe.com")


def stripe_id(value, prefix):
    if not isinstance(value, str) or not re.fullmatch(prefix + r"_[A-Za-z0-9_]{1,200}", value):
        raise Problem("Stripe returned an invalid identifier.", 502)
    return value


def reconcile(event):
    event_type = event.get("type")
    if not isinstance(event_type, str) or event_type not in EVENTS:
        return
    live = os.environ["STRIPE_SECRET_KEY"].startswith(("sk_live_", "rk_live_"))
    if event.get("livemode") is not live:
        return
    obj = event.get("data", {}).get("object", {})
    is_checkout = event_type.startswith("checkout.")
    is_invoice = event_type.startswith("invoice.")
    invoice_subscription = None
    if is_invoice:
        details = (obj.get("parent") or {}).get("subscription_details") or {}
        invoice_subscription = details.get("subscription")
        with saas.registry() as db:
            owner = db.execute("SELECT company FROM billing WHERE subscription=?", (invoice_subscription,)).fetchone()
        company_id = owner["company"] if owner else None
    else:
        company_id = obj.get("client_reference_id") if is_checkout else (obj.get("metadata") or {}).get("teamdesk_company")
    if not isinstance(company_id, str) or not re.fullmatch(r"[a-f0-9]{32}", company_id):
        return
    with lock(company_id):
        row = account(company_id)
        if not row or (is_checkout and obj.get("id") != row["checkout"]):
            return
        if event_type == "checkout.session.expired":
            with saas.registry(True) as db:
                db.execute("UPDATE billing SET checkout=NULL,checkout_attempt=NULL WHERE company=?", (company_id,))
            return
        candidate = invoice_subscription if is_invoice else obj.get("subscription") if is_checkout else obj.get("id")
        if not candidate:
            return
        subscription_id = stripe_id(candidate, "sub")
        if row["subscription"] != subscription_id and not is_checkout:
            return
        subscription = request("subscriptions/" + subscription_id + "?expand%5B%5D=latest_invoice")
        customer = stripe_id(subscription.get("customer"), "cus")
        if (subscription.get("id") != subscription_id or (subscription.get("metadata") or {}).get("teamdesk_company") != company_id
                or (row["customer"] and row["customer"] != customer)):
            raise Problem("Stripe subscription does not match the workspace.", 409)
        items = subscription.get("items", {}).get("data", [])
        if len(items) != 1 or items[0].get("quantity") != 1:
            raise Problem("Stripe must have one subscription item with quantity one.", 409)
        plans = {price: name for name, price in prices().items()}
        plan = plans.get(items[0].get("price", {}).get("id"))
        expiry = items[0].get("current_period_end")
        status = subscription.get("status")
        if not plan or type(expiry) is not int or not isinstance(status, str):
            raise Problem("Stripe subscription does not match a configured plan.", 409)
        invoice = subscription.get("latest_invoice") or {}
        paid = isinstance(invoice, dict) and invoice.get("status") == "paid"
        with saas.registry(True) as db:
            db.execute("UPDATE billing SET customer=?,subscription=?,status=? WHERE company=?",
                       (customer, subscription_id, status, company_id))
            db.execute("UPDATE companies SET plan=?,expires=? WHERE id=?",
                       (plan, expiry if paid and status == "active" else int(time.time()), company_id))
