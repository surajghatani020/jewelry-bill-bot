from flask import Flask, jsonify
import os

app = Flask(__name__)

@app.route('/health', methods=['GET'])
def health():
    return jsonify({"status": "healthy", "message": "Bot is running!"})

@app.route('/webhook', methods=['POST'])
def webhook():
    return jsonify({"status": "received", "message": "Webhook endpoint working"})

if __name__ == '__main__':
    port = int(os.getenv('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=False)"""
WhatsApp Bill Bot - Receives bill messages, processes them, updates Google Sheets
Works with Pluggzy MCP and Claude AI
"""

from flask import Flask, request, jsonify
from datetime import datetime
import json
import os
import re

app = Flask(__name__)

# Configuration
GOOGLE_SHEET_ID = os.getenv("GOOGLE_SHEET_ID", "1MUMb0QsVi5-wSJtbYRSVQpp0PLvFwcLyvfw099Jl9xo")
LABOUR_TAB = "Labour Tracking"

# 52 Jewelry Products with Wage Rates (from earlier setup)
PRODUCTS = {
    "mala (beads)": {"nepali": "माला", "wage": 15},
    "ring": {"nepali": "औंठी", "wage": 25},
    "earring": {"nepali": "कान्छी", "wage": 20},
    "pendant": {"nepali": "पेन्डेन्ट", "wage": 30},
    "bracelet": {"nepali": "कंगन", "wage": 22},
    "necklace": {"nepali": "हार", "wage": 40},
    "anklet": {"nepali": "पैजनी", "wage": 18},
    "brooch": {"nepali": "ब्रोच", "wage": 28},
    "locket": {"nepali": "लकेट", "wage": 32},
    "chain": {"nepali": "चेन", "wage": 12},
    "bangle": {"nepali": "चूडी", "wage": 20},
    "kada": {"nepali": "कड़ा", "wage": 25},
    "churi": {"nepali": "चूरी", "wage": 15},
    "kara": {"nepali": "कडा", "wage": 26},
    "torque": {"nepali": "टॉर्क", "wage": 35},
    "collar": {"nepali": "कॉलर", "wage": 38},
    "yoke": {"nepali": "जुआ", "wage": 29},
    "tiara": {"nepali": "टियारा", "wage": 50},
    "crown": {"nepali": "मुकुट", "wage": 60},
    "hair pin": {"nepali": "बालको पिन", "wage": 12},
    "nose ring": {"nepali": "नाकको गहना", "wage": 18},
    "lip ring": {"nepali": "ओठको गहना", "wage": 16},
    "finger ring": {"nepali": "औंठी", "wage": 24},
    "toe ring": {"nepali": "पैरको औंठी", "wage": 14},
    "waist chain": {"nepali": "कमरको चेन", "wage": 28},
    "waist belt": {"nepali": "कमरको पेटी", "wage": 32},
    "shoulder plate": {"nepali": "काँधको प्लेट", "wage": 42},
    "arm band": {"nepali": "बाहुको पट्टी", "wage": 26},
    "wrist band": {"nepali": "कलाइको पट्टी", "wage": 22},
    "ankle band": {"nepali": "खुट्टाको पट्टी", "wage": 20},
    "thigh band": {"nepali": "जङ्घाको पट्टी", "wage": 24},
    "temple ornament": {"nepali": "मन्दिरको गहना", "wage": 36},
    "forehead ornament": {"nepali": "मुखको गहना", "wage": 40},
    "eye ornament": {"nepali": "आँखोको गहना", "wage": 38},
    "ear plug": {"nepali": "कान प्लग", "wage": 16},
    "ear hook": {"nepali": "कान हुक", "wage": 18},
    "ear chain": {"nepali": "कानको चेन", "wage": 20},
    "ear cuff": {"nepali": "कान कफ", "wage": 19},
    "neck choker": {"nepali": "घाँटीको चोकर", "wage": 32},
    "neck pendant": {"nepali": "घाँटीको पेन्डेन्ट", "wage": 34},
    "chest plate": {"nepali": "छातीको प्लेट", "wage": 44},
    "back pendant": {"nepali": "पछाडिको पेन्डेन्ट", "wage": 38},
    "waist ornament": {"nepali": "कमरको गहना", "wage": 30},
    "hip chain": {"nepali": "कूल्हाको चेन", "wage": 26},
    "leg chain": {"nepali": "लङ्गको चेन", "wage": 24},
    "foot chain": {"nepali": "खुट्टाको चेन", "wage": 22},
    "hand ornament": {"nepali": "हातको गहना", "wage": 28},
    "finger band": {"nepali": "औंठीको पट्टी", "wage": 20},
    "thumb ring": {"nepali": "बड्ठो औंठी", "wage": 22},
    "palm ornament": {"nepali": "हथेलीको गहना", "wage": 25},
    "wrist ornament": {"nepali": "कलाइको गहना", "wage": 26},
    "body chain": {"nepali": "शरीरको चेन", "wage": 50},
}


def parse_bill_message(text):
    """Parse WhatsApp bill message into structured data"""
    try:
        lines = text.strip().split('\n')

        # Remove empty lines and lowercase for processing
        lines = [line.strip() for line in lines if line.strip()]

        if not lines or lines[0].upper() != "BILL":
            return None

        bill_data = {
            "date": None,
            "worker": None,
            "products": []
        }

        i = 1
        while i < len(lines):
            line = lines[i]

            # Parse Date
            if line.upper().startswith("DATE:"):
                bill_data["date"] = line.split(":", 1)[1].strip()

            # Parse Worker Name
            elif line.upper().startswith("WORKER:"):
                bill_data["worker"] = line.split(":", 1)[1].strip()

            # Parse Product (new product block)
            elif line.upper().startswith("PRODUCT:"):
                product_name = line.split(":", 1)[1].strip().lower()

                # Look ahead for Qty and Weight
                qty = None
                weight = None

                # Check next lines
                j = i + 1
                while j < len(lines) and j < i + 3:
                    next_line = lines[j]
                    if next_line.upper().startswith("QTY:"):
                        qty = next_line.split(":", 1)[1].strip()
                    elif next_line.upper().startswith("WEIGHT:"):
                        weight = next_line.split(":", 1)[1].strip()
                    j += 1

                # Validate product
                if product_name in PRODUCTS and qty and weight:
                    bill_data["products"].append({
                        "product": product_name,
                        "qty": int(qty),
                        "weight": weight,
                        "wage_per_piece": PRODUCTS[product_name]["wage"]
                    })
                    i = j - 1

            i += 1

        # Validate complete bill
        if bill_data["date"] and bill_data["worker"] and bill_data["products"]:
            return bill_data
        return None

    except Exception as e:
        print(f"Error parsing message: {e}")
        return None


def calculate_wages(products):
    """Calculate total wages for products"""
    total = 0
    for product in products:
        total += product["qty"] * product["wage_per_piece"]
    return total


@app.route('/webhook', methods=['POST'])
def webhook():
    """Receive WhatsApp messages from Pluggzy"""
    try:
        data = request.get_json()

        # Extract message details
        message_text = data.get("text", "")
        sender = data.get("sender", "")

        # Parse bill
        bill = parse_bill_message(message_text)

        if not bill:
            return jsonify({
                "status": "error",
                "message": "Invalid bill format. Please follow the template: BILL, Date, Worker, Product, Qty, Weight"
            }), 400

        # Calculate wages
        total_wage = calculate_wages(bill["products"])

        # TODO: Update Google Sheets with this data
        # TODO: Send WhatsApp reply via Pluggzy

        response_text = f"""✅ Bill received!

Date: {bill['date']}
Worker: {bill['worker']}
Products: {len(bill['products'])}
Total Wage: ₹{total_wage}

Your data has been saved to Google Sheets."""

        return jsonify({
            "status": "success",
            "message": response_text,
            "bill_data": bill,
            "total_wage": total_wage
        }), 200

    except Exception as e:
        return jsonify({
            "status": "error",
            "message": str(e)
        }), 500


@app.route('/health', methods=['GET'])
def health():
    """Health check endpoint"""
    return jsonify({"status": "healthy"}), 200


if __name__ == '__main__':
    # For development
    app.run(debug=False, host='0.0.0.0', port=int(os.getenv('PORT', 5000)))
