"""
WhatsApp Bill Bot - Receives bill messages, processes them, saves them to Google Sheets
Works with Pluggzy MCP and Claude AI
"""

from flask import Flask, request, jsonify
from datetime import datetime, timezone, timedelta
import os
import re
import unicodedata
import requests

app = Flask(__name__)

# Configuration (set these in Render -> Environment)
SHEETS_WEBHOOK_URL = os.getenv("SHEETS_WEBHOOK_URL")  # Google Apps Script web app URL
SHEETS_SECRET = os.getenv("SHEETS_SECRET")  # must match the secret inside the Apps Script
WEBHOOK_KEY = os.getenv("WEBHOOK_KEY")  # if set, /webhook requires ?key=<this value>
IST = timezone(timedelta(hours=5, minutes=30))

FORMAT_HELP = (
    "Please send the bill like this:\n"
    "BILL\n"
    "Date: 2026-12-19\n"
    "Worker: Ramesh\n"
    "Product: 25\n"
    "Qty: 10\n"
    "Weight: 25g\n"
    "(Product = the number from the product list. Repeat Product/Qty/Weight for each product.)"
)

# The 52 real products, copied from the "Products Reference" tab of the Google Sheet:
# (number, name, wage per piece in rupees). If a rate changes, change it here AND in the sheet.
# Some names appear twice with different wages (e.g. #5 and #21), so workers use the NUMBER.
PRODUCTS = [
    (1, "साइड पिस", 150),
    (2, "C लकेट", 200),
    (3, "डसमल", 200),
    (4, "मयूर लकेट", 250),
    (5, "स्टार हार", 300),
    (6, "चिम्टी", 250),
    (7, "कुन्दन जीडी", 85),
    (8, "नथिया", 800),
    (9, "कली फूल जीडी", 100),
    (10, "कान्छी तिलहरी", 300),
    (11, "कलशा जीडी", 450),
    (12, "सोली जीडी", 800),
    (13, "गुच्छा", 300),
    (14, "पायल लकेट", 250),
    (15, "चन्द्रमा", 250),
    (16, "बेबी लकेट", 250),
    (17, "हरफुली", 250),
    (18, "बिन्डी हार", 500),
    (19, "लकेट", 250),
    (20, "डबल चन्द्रमा", 300),
    (21, "स्टार हार", 500),
    (22, "३ पिस लकेट", 300),
    (23, "साइड पिस", 150),
    (24, "कुन्दनी लकेट", 250),
    (25, "औँठी", 200),
    (26, "टप", 200),
    (27, "पिस हार", 500),
    (28, "नवरत्न लकेट", 250),
    (29, "खुकुरी", 200),
    (30, "छड्के", 500),
    (31, "जन्तर", 500),
    (32, "मायालु", 200),
    (33, "श्रीफल", 450),
    (34, "किरकिरे बेली जीडी", 800),
    (35, "पञ्चरत्ने चुरा", 800),
    (36, "बेबी लकेट", 200),
    (37, "मायालु", 200),
    (38, "नवरत्न औँठी", 200),
    (39, "पाइप लकेट", 250),
    (40, "नवरत्न चन्द्रमा", 250),
    (41, "गुच्छा", 300),
    (42, "डबल चन्द्रमा", 300),
    (43, "स्टार हार (STR)", 500),
    (44, "स्टेप मङ्गलसूत्र", 350),
    (45, "C लकेट", 250),
    (46, "चोकर", 500),
    (47, "८ पिस गुच्छा", 350),
    (48, "६ पिस स्टार हार", 300),
    (49, "मुन्द्री बेवा", 100),
    (50, "आनी लकेट", 150),
    (51, "१४ पिस फूल टेम्पल हार", 700),
    (52, "५ पिस फूल टेम्पल हार", 300),
]

DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def normalize(text):
    """Make names comparable: same Unicode form, Devanagari digits -> 0-9, one space, lowercase."""
    text = unicodedata.normalize("NFC", text).translate(DIGITS)
    return " ".join(text.lower().split())


PRODUCT_BY_NUMBER = {p[0]: p for p in PRODUCTS}
PRODUCTS_BY_NAME = {}
for _p in PRODUCTS:
    PRODUCTS_BY_NAME.setdefault(normalize(_p[1]), []).append(_p)


def find_product(text):
    """Look a product up by number or by name. Returns (product, None) or (None, error message).
    Never guesses: a name that has two different wages is rejected."""
    key = normalize(text)
    if re.fullmatch(r"[0-9]+", key):
        product = PRODUCT_BY_NUMBER.get(int(key))
        if not product:
            return None, f"Product number {key} does not exist. Use a number from 1 to {len(PRODUCTS)}."
        return product, None

    matches = PRODUCTS_BY_NAME.get(key, [])
    if not matches:
        return None, f"Product '{text}' was not found. Please use the product number from the list."
    if len({p[2] for p in matches}) > 1:
        options = ", ".join(f"#{p[0]} (Rs {p[2]})" for p in matches)
        return None, f"'{text}' has more than one rate: {options}. Please write the product number instead."
    return matches[0], None


def finish_block(block, bill):
    """Check one Product/Qty/Weight block and add it to the bill. Returns an error message or None."""
    product, error = find_product(block["name"])
    if error:
        return error
    number, name, wage = product
    label = f"#{number} {name}"

    qty_text = normalize(block["qty"] or "")
    if not re.fullmatch(r"[0-9]+", qty_text) or int(qty_text) < 1:
        return f"Qty for {label} must be a whole number like 10."
    if not block["weight"]:
        return f"Weight is missing for {label}."

    bill["products"].append({
        "no": number,
        "name": name,
        "qty": int(qty_text),
        "weight": block["weight"],
        "wage_per_piece": wage,
    })
    return None


def parse_bill_message(text):
    """Parse a WhatsApp bill. Returns (bill, None) or (None, error message).
    Anything it cannot read clearly rejects the WHOLE bill, so wages are never silently wrong."""
    lines = [line.strip() for line in (text or "").strip().split("\n") if line.strip()]
    if not lines or lines[0].upper() != "BILL":
        return None, "The message must start with the word BILL."

    bill = {"date": None, "worker": None, "products": []}
    block = None  # the Product/Qty/Weight group currently being read

    for line in lines[1:]:
        if ":" not in line:
            return None, f"I could not understand this line: '{line}'."
        key, value = line.split(":", 1)
        key, value = key.strip().upper(), value.strip()

        if key == "DATE":
            if bill["date"]:
                return None, "Date appears twice."
            bill["date"] = value
        elif key == "WORKER":
            if bill["worker"]:
                return None, "Worker appears twice."
            bill["worker"] = value
        elif key == "PRODUCT":
            if block:
                error = finish_block(block, bill)
                if error:
                    return None, error
            block = {"name": value, "qty": None, "weight": None}
        elif key in ("QTY", "WEIGHT"):
            if block is None:
                return None, f"{key.title()} must come after a Product line."
            field = key.lower()
            if block[field] is not None:
                return None, f"{key.title()} appears twice for the same product."
            block[field] = value
        else:
            return None, f"I could not understand this line: '{line}'."

    if block:
        error = finish_block(block, bill)
        if error:
            return None, error

    if not bill["date"]:
        return None, "Date is missing."
    if not bill["worker"]:
        return None, "Worker name is missing."
    if not bill["products"]:
        return None, "No products found in the bill."
    return bill, None


def calculate_wages(products):
    """Calculate total wages for products"""
    total = 0
    for product in products:
        total += product["qty"] * product["wage_per_piece"]
    return total


def save_to_sheet(bill, sender):
    """Append one row per product to the Labour Tracking tab. Returns True only if the sheet confirms."""
    if not SHEETS_WEBHOOK_URL:
        print("SHEETS_WEBHOOK_URL is not set; bill not saved")
        return False

    received_at = datetime.now(IST).strftime("%Y-%m-%d %H:%M")
    rows = [
        [
            bill["date"],
            bill["worker"],
            f"{p['name']} (#{p['no']})",
            p["qty"],
            p["wage_per_piece"],
            p["qty"] * p["wage_per_piece"],
            p["weight"],
            sender,
            received_at,
        ]
        for p in bill["products"]
    ]

    try:
        resp = requests.post(
            SHEETS_WEBHOOK_URL,
            json={"secret": SHEETS_SECRET, "rows": rows},
            timeout=25,
        )
        result = resp.json()
        if result.get("ok") is True:
            return True
        print(f"Sheet rejected the rows: {result}")
        return False
    except Exception as e:
        print(f"Error saving to sheet: {e}")
        return False


@app.route('/webhook', methods=['POST'])
def webhook():
    """Receive WhatsApp messages from Pluggzy"""
    if WEBHOOK_KEY and request.args.get("key") != WEBHOOK_KEY:
        return jsonify({"status": "error", "message": "unauthorized"}), 401

    try:
        data = request.get_json(silent=True) or {}
        message_text = data.get("text", "")
        sender = data.get("sender", "")

        bill, error = parse_bill_message(message_text)
        if error:
            return jsonify({
                "status": "error",
                "saved": False,
                "message": f"{error}\n\n{FORMAT_HELP}",
            }), 400

        total_wage = calculate_wages(bill["products"])
        saved = save_to_sheet(bill, sender)

        # TODO: Send WhatsApp reply via Pluggzy

        if saved:
            save_line = "Your bill has been saved to Google Sheets."
        else:
            save_line = "WARNING: your bill could NOT be saved. Please tell the manager."

        product_lines = "\n".join(
            f"- #{p['no']} {p['name']} x {p['qty']} = Rs {p['qty'] * p['wage_per_piece']}"
            for p in bill["products"]
        )
        response_text = (
            "✅ Bill received!\n\n"
            f"Date: {bill['date']}\n"
            f"Worker: {bill['worker']}\n"
            f"{product_lines}\n\n"
            f"Total Wage: Rs {total_wage}\n\n"
            f"{save_line}"
        )

        return jsonify({
            "status": "success" if saved else "error",
            "saved": saved,
            "message": response_text,
            "bill_data": bill,
            "total_wage": total_wage
        }), (200 if saved else 502)

    except Exception as e:
        return jsonify({
            "status": "error",
            "saved": False,
            "message": str(e)
        }), 500


@app.route('/health', methods=['GET'])
def health():
    """Health check endpoint"""
    return jsonify({"status": "healthy"}), 200


if __name__ == '__main__':
    # For development
    app.run(debug=False, host='0.0.0.0', port=int(os.getenv('PORT', 5000)))
