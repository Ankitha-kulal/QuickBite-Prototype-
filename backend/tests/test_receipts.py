# ruff: noqa: F811  (the imported `chat` fixture is named again as a parameter)
"""Receipt photos at intake: fake vision model, real services and ownership rules."""

import uuid
from datetime import date

import pytest
from sqlalchemy.orm import Session, sessionmaker
from test_chat_api import PREFIX, Chat, chat  # noqa: F401
from test_complaints import cases, say
from test_investigation import png, reading, upload

from app.agents.receipts import printed_date
from app.models.tables import Attachment


def receipt(**values) -> str:
    base = {
        "kind": "receipt",
        "merchant_name": "QuickBite",
        "store": "QuickBite - Indiranagar",
        "receipt_no": "R-30981",
        "total_text": "Rs. 348.00",
    }
    return reading(**{**base, **values})


async def send_receipt(
    chat: Chat, auth: dict, conversation: str, seen: str, text: str = "", *items: str
) -> dict:
    photo = (await upload(chat, auth, png())).json()["attachment_id"]
    chat.vision.script.append(seen)
    later, chat.model.script = chat.model.script, []  # extraction is the first call
    chat.model.extraction(*items)
    chat.model.script += later
    response = await chat.http.post(
        f"{PREFIX}/{conversation}/messages",
        headers=auth,
        json={"client_message_id": str(uuid.uuid4()), "text": text, "attachment_ids": [photo]},
    )
    assert response.status_code == 200, response.text
    return {**response.json(), "photo": photo}


def attachment(db: sessionmaker[Session], attachment_id: str) -> Attachment:
    with db() as session:
        return session.get(Attachment, uuid.UUID(attachment_id))


async def test_another_companys_receipt_matches_nothing(chat: Chat, db) -> None:
    auth, conversation = await chat.start()
    other = receipt(
        merchant_name="Burger Barn",
        store="Main Street",
        receipt_no="#418",
        total_text="$12.50",
        date_text="12/26/2026 13:05",
        lines=[
            {"name": "Cheese Burger", "quantity": 2},
            {"name": "VISA card ****4242", "quantity": None},
            {"name": "Loyalty member 99", "quantity": None},
        ],
        observations=["card XXXX-4242"],
    )
    chat.model.lookup()

    body = await send_receipt(chat, auth, conversation, other, "fries missing", "fries")

    for said in (
        "could not find order or receipt number 418",
        "It is not from our records",
        "Main Street",
        "12/26/2026 13:05",
        "2 x Cheese Burger",
        "$12.50",
        "connect you to support",
    ):
        assert said in body["reply"]
    assert "4242" not in body["reply"] and "Loyalty" not in body["reply"]
    assert "4242" not in str(attachment(db, body["photo"]).reading)
    assert "QB-" not in body["reply"] and body["status"] == "awaiting_customer"
    assert cases(db) == []
    assert attachment(db, body["photo"]).reading["merchant_name"] == "Burger Barn"

    # A later proposal says the receipt did not support it.
    chat.model.pending("answer")
    chat.model.extraction("fries")
    chat.model.lookup()
    later = await say(chat, auth, conversation, "it was the fries from my last order")
    assert "did not match" in later["reply"] and "QB-58213" in later["reply"]


async def test_unlinked_kiosk_receipt_is_receipt_only(chat: Chat, db) -> None:
    auth, conversation = await chat.start()

    body = await send_receipt(
        chat, auth, conversation, receipt(), "the fries were missing", "fries"
    )

    [case] = cases(db)
    assert (case.order_id, case.ownership) == ("K-7741", "receipt_only")
    assert "number R-30981" in body["reply"] and "matches a kiosk order" in body["reply"]
    assert "K-7741" not in body["reply"] and "Burger" not in body["reply"]
    assert attachment(db, body["photo"]).case_id == case.case_id


async def test_photo_only_receipt_then_the_item(chat: Chat, db) -> None:
    auth, conversation = await chat.start()

    first = await send_receipt(chat, auth, conversation, receipt())
    chat.model.pending("answer")
    chat.model.extraction("fries")
    await say(chat, auth, conversation, "the fries were missing")

    assert "matches a kiosk order" in first["reply"] and "Which item" in first["reply"]
    assert cases(db)[0].order_id == "K-7741"


async def test_app_receipt_still_needs_confirmation(chat: Chat, db) -> None:
    auth, conversation = await chat.start()
    own = receipt(receipt_no="QB-58213", store=None, total_text="₹348")

    body = await send_receipt(chat, auth, conversation, own, "fries missing", "fries")

    assert "matches an order on your account" in body["reply"] and "yes or no" in body["reply"]
    assert cases(db) == []
    await say(chat, auth, conversation, "yes")
    assert cases(db)[0].order_id == "QB-58213"


@pytest.mark.parametrize(
    ("values", "what"),
    [({"total_text": "Rs 999"}, "total"), ({"date_text": "01/01/2020"}, "date")],
)
async def test_receipt_that_disagrees_with_the_record_is_not_used(
    chat: Chat, db, values, what
) -> None:
    auth, conversation = await chat.start()
    chat.model.lookup()
    wrong = receipt(**{"receipt_no": "QB-58213", "total_text": "Rs 348", **values})

    body = await send_receipt(chat, auth, conversation, wrong, "fries missing", "fries")

    assert f"the {what} on the photo does not match" in body["reply"]
    assert "yes or no" not in body["reply"] and cases(db) == []


async def test_foreign_order_id_on_a_receipt_reveals_nothing(chat: Chat, db) -> None:
    auth, conversation = await chat.start("CUST-2002")
    chat.model.lookup()
    stolen = receipt(receipt_no="QB-58213", store="Koramangala")

    body = await send_receipt(chat, auth, conversation, stolen, "fries missing", "fries")

    assert "matches none of our orders" in body["reply"] and "Peri" not in body["reply"]
    assert cases(db) == []


@pytest.mark.parametrize(
    "seen",
    [
        receipt(receipt_no=None),
        receipt(store=None),
        reading(kind="other", image_quality="blurry"),
    ],
)
async def test_unreadable_asks_the_customer_to_type(chat: Chat, db, seen: str) -> None:
    auth, conversation = await chat.start()
    chat.model.lookup()

    body = await send_receipt(chat, auth, conversation, seen, "fries missing", "fries")

    assert "type the order or receipt number and the store" in body["reply"]
    assert body["pending_question"] in body["reply"] and cases(db) == []


async def test_kiosk_limit_applies_to_receipts(chat: Chat, db) -> None:
    auth, conversation = await chat.start()
    for n in range(5):
        await chat.http.post(
            "/mock/orders/kiosk/match",
            headers={"X-Customer-Id": "CUST-1001"},
            json={"receipt_no": f"R-{n}", "store": "x"},
        )
    chat.model.lookup()

    body = await send_receipt(chat, auth, conversation, receipt(), "fries missing", "fries")

    assert "could not check it just now" in body["reply"] and cases(db) == []


async def test_photo_on_an_existing_case_is_read_and_recorded(chat: Chat, db) -> None:
    auth, conversation = await chat.start()
    await send_receipt(chat, auth, conversation, receipt(), "fries missing", "fries")

    again, second = await chat.start()
    linked = await send_receipt(chat, again, second, receipt(), "fries missing", "fries")
    chat.vision.script.append(reading(items_visible=["tray"]))
    photo = (await upload(chat, again, png())).json()["attachment_id"]
    await chat.http.post(
        f"{PREFIX}/{second}/messages",
        headers=again,
        json={"client_message_id": str(uuid.uuid4()), "text": "", "attachment_ids": [photo]},
    )

    [case] = cases(db)
    assert "already have a case" in linked["reply"]
    for attachment_id in (linked["photo"], photo):
        stored = attachment(db, attachment_id)
        assert stored.case_id == case.case_id and stored.reading


async def test_history_lists_attachments_and_only_the_owner_can_fetch(chat: Chat) -> None:
    auth, conversation = await chat.start()
    sent = await send_receipt(chat, auth, conversation, receipt())
    url = f"/ai/v1/attachments/{sent['photo']}"

    history = (await chat.http.get(f"{PREFIX}/{conversation}/messages", headers=auth)).json()
    mine = await chat.http.get(url, headers=auth)
    theirs = await chat.http.get(url, headers=await chat.login("CUST-2002"))
    anonymous = await chat.http.get(url)
    bad = await chat.http.get("/ai/v1/attachments/nope", headers=auth)

    assert [m["attachment_ids"] for m in history["messages"]] == [[sent["photo"]], []]
    assert mine.status_code == 200 and mine.headers["content-type"] == "image/png"
    assert mine.content.startswith(b"\x89PNG")
    assert (theirs.status_code, anonymous.status_code, bad.status_code) == (404, 401, 404)


@pytest.mark.parametrize(
    "text", ["26/12/2026 13:05", "26-Dec-2026", "December 26, 2026", "2026-12-26"]
)
def test_receipt_dates(text: str) -> None:
    assert printed_date(text) == date(2026, 12, 26)


async def test_bare_foreign_receipt_offers_resend_or_support(chat: Chat, db) -> None:
    auth, conversation = await chat.start()

    body = await send_receipt(chat, auth, conversation, receipt(merchant_name="Burger Barn"))

    assert "matches none of our orders" in body["reply"]
    assert "connect you to support" in body["pending_question"] and cases(db) == []
