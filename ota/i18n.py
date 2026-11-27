"""Tiny English -> Tamil dictionary for menus and the floor-staff screens
(production, purchases, stock, salesman). Anything not listed stays English."""

TA = {
    # groups / menu
    "Overview": "கண்ணோட்டம்", "Sell": "விற்பனை", "Make": "உற்பத்தி", "Books": "கணக்கு", "Admin": "நிர்வாகம்",
    "Dashboard": "டாஷ்போர்டு", "New order": "புதிய ஆர்டர்", "My orders": "என் ஆர்டர்கள்", "Orders": "ஆர்டர்கள்",
    "Invoices": "இன்வாய்ஸ்கள்", "Payments": "பணம் வரவு", "Purchases": "கொள்முதல்", "Production": "உற்பத்தி",
    "Recipes (BOM)": "செய்முறை (BOM)", "Stock": "இருப்பு", "Reports": "அறிக்கைகள்", "Audit log": "தணிக்கை பதிவு",
    "Masters": "மாஸ்டர்கள்", "Settings": "அமைப்புகள்", "Change password": "கடவுச்சொல் மாற்று", "Logout": "வெளியேறு",
    "salesman": "விற்பனையாளர்", "admin": "நிர்வாகி", "production": "உற்பத்தி மேற்பார்வையாளர்",
    "accountant": "கணக்காளர்", "owner": "உரிமையாளர்",
    "Search orders, invoices, customers…": "ஆர்டர், இன்வாய்ஸ், வாடிக்கையாளர் தேடு…", "Type to search…": "தேட தட்டச்சு செய்யவும்…",
    "move": "நகர்த்து", "open": "திற",
    # production floor
    "Start a production run": "உற்பத்தி தொடங்கு", "Product": "பொருள்", "Batches": "பேட்ச்கள்",
    "Next: enter actuals →": "அடுத்து: உண்மை அளவுகள் →", "Material": "மூலப்பொருள்", "Standard (BOM)": "நிலையான அளவு (BOM)",
    "In stock": "இருப்பில்", "Actual issued / consumed": "உண்மையில் பயன்படுத்தியது", "Actual good packets": "நல்ல பாக்கெட்டுகள்",
    "Product scrap / broken (kg)": "உடைந்தது / வீணானது (கி.கி)", "Date": "தேதி", "Notes": "குறிப்பு", "Post run": "உற்பத்தியை பதிவு செய்",
    "damaged": "சேதம்", "good packets + damaged": "நல்ல பாக்கெட் + சேதம்",
    "Expected output": "எதிர்பார்த்த உற்பத்தி", "Actual good output": "உண்மை உற்பத்தி", "Yield variance": "உற்பத்தி வேறுபாடு",
    "Cost per packet": "ஒரு பாக்கெட் செலவு", "Planned vs actual consumption": "திட்டம் vs உண்மை பயன்பாடு",
    "Planned": "திட்டம்", "Actual": "உண்மை", "Variance": "வேறுபாடு", "beyond tolerance": "வரம்பை மீறியது", "ok": "சரி",
    "Add overhead to this run": "இந்த உற்பத்திக்கு செலவு சேர்", "Labour": "கூலி", "Gas / power": "எரிவாயு / மின்சாரம்", "Other": "மற்றவை",
    "Amount (₹)": "தொகை (₹)", "Add": "சேர்", "Plan from pending orders": "நிலுவை ஆர்டர்களுக்கான திட்டம்",
    "Monthly overhead (not tied to one run)": "மாத செலவு (எல்லா உற்பத்திக்கும்)",
    "Record purchase": "கொள்முதலை பதிவு செய்", "Supplier": "சப்ளையர்", "Supplier invoice no.": "சப்ளையர் பில் எண்",
    "Item": "பொருள்", "Qty": "அளவு", "Unit": "அலகு", "Rate per stock unit (₹)": "ஒரு அலகு விலை (₹)", "Batch": "பேட்ச்", "Expiry": "காலாவதி",
    "Purchases / raw-material receipts": "கொள்முதல் / மூலப்பொருள் வரவு",
    "Stock (live, from ledger)": "இருப்பு (நேரடி)", "On hand": "இருப்பு", "Reserved": "ஒதுக்கப்பட்டது", "Value": "மதிப்பு",
    "Avg rate": "சராசரி விலை", "Stock adjustment (physical count)": "இருப்பு சரிசெய்தல் (நேரடி எண்ணிக்கை)",
    "Reason": "காரணம்", "Post adjustment": "சரிசெய்தலை பதிவு செய்", "low": "குறைவு",
    "Bill of Materials": "செய்முறை (BOM)",
    # salesman
    "Customer": "வாடிக்கையாளர்", "-- choose customer --": "-- வாடிக்கையாளரை தேர்வு செய் --", "Remarks (optional)": "குறிப்பு (விருப்பம்)",
    "Submit order": "ஆர்டர் அனுப்பு", "Waiting to sync": "அனுப்ப காத்திருக்கிறது", "None": "இல்லை",
    "Repeat last order": "கடைசி ஆர்டரை மீண்டும்", "Last order": "கடைசி ஆர்டர்",
    "Today": "இன்று", "Customers": "வாடிக்கையாளர்கள்", "Notifications": "அறிவிப்புகள்", "Batch trace": "பேட்ச் தடம்", "This month's target": "இந்த மாத இலக்கு",
    "Customer-wise sales (invoiced)": "வாடிக்கையாளர் வாரியான விற்பனை",
}


def translate(text: str, lang: str) -> str:
    if lang == "ta":
        return TA.get(text, text)
    return text
