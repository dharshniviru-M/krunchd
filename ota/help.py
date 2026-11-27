"""Short 'how to use this page' tips for the ? button, in English and Tamil."""

HELP = {
    "today": ("Your day at a glance", [
        "The to-do list shows only what needs you. Tick an item once you have seen it.",
        "Quick buttons at the top jump to the most common jobs.",
        "Smart reorder tells you what raw material to buy before it runs out.",
        "Share today's summary with the owner on WhatsApp in one tap."],
        "இன்றைய வேலைகள்", [
        "உங்களுக்கான வேலைகள் மட்டும் இங்கே வரும். பார்த்ததும் டிக் செய்யுங்கள்.",
        "மேலே உள்ள பொத்தான்கள் அடிக்கடி செய்யும் வேலைகளுக்கு நேரடியாக கொண்டு செல்லும்.",
        "எந்த மூலப்பொருள் தீரப்போகிறது, எவ்வளவு வாங்க வேண்டும் என்று Smart reorder சொல்லும்.",
        "இன்றைய சுருக்கத்தை WhatsApp-ல் ஒரே தட்டில் அனுப்பலாம்."]),
    "sales_new": ("Booking an order", [
        "Pick the shop. If they ordered before, tap 'Repeat last order' to fill it in.",
        "Use + / − or '+1 carton' (20 packets). The total updates as you tap.",
        "No signal? Submit anyway. The order waits on your phone and sends itself later.",
        "Prices come from the price list; you cannot change them here."],
        "ஆர்டர் பதிவு", [
        "கடையைத் தேர்வு செய்யுங்கள். முன்பு ஆர்டர் செய்திருந்தால் 'Repeat last order' தட்டுங்கள்.",
        "+ / − அல்லது '+1 carton' (20 பாக்கெட்) பயன்படுத்துங்கள்.",
        "சிக்னல் இல்லையா? அப்படியே அனுப்புங்கள். நெட் வந்ததும் தானாக போகும்.",
        "விலை பட்டியலிலிருந்து வரும்; இங்கே மாற்ற முடியாது."]),
    "orders": ("Orders inbox", [
        "New orders from salesmen land here. Open one to check stock and credit.",
        "Use the filter buttons to see only new, on-hold or dispatched orders."], None, None),
    "order_detail": ("Approving an order", [
        "Green 'Covered' means enough finished goods; red means short. Approval is blocked when short.",
        "The credit check shows what the shop would owe after this order. Over the limit needs a reason.",
        "'Approve & raise GST invoice' does both in one click. CGST+SGST or IGST is picked from the shop's state.",
        "Hold the order if production will make more soon; reject it with a reason otherwise."], None, None),
    "invoice_detail": ("Invoice", [
        "Download the PDF, share it on WhatsApp, or print the delivery challan for the driver.",
        "Record dispatch when goods leave: stock goes down batch by batch, oldest expiry first.",
        "Mistake? Cancel with a credit note. Posted invoices are never deleted."], None, None),
    "payments": ("Money in", [
        "Record each payment against an invoice, or on account.",
        "'Remind' opens WhatsApp with a polite message listing every unpaid invoice.",
        "The ageing report shows how old each customer's dues are."], None, None),
    "customers": ("Customers", ["Type in the box to filter. Open a customer for their statement, orders and pay-by-QR."], None, None),
    "customer_detail": ("Customer account", [
        "The statement shows every invoice, payment and credit note with a running balance.",
        "Send the statement PDF on WhatsApp, or let the shop scan the UPI QR to pay on the spot."], None, None),
    "purchases": ("Receiving raw material", [
        "Enter what arrived and the rate before GST. Stock and average cost update at once.",
        "Open 'Smart reorder suggestions' and press 'Fill the form' to pre-fill quantities and last rates."],
        "மூலப்பொருள் வரவு", [
        "வந்த அளவையும் GST இல்லாத விலையையும் உள்ளிடுங்கள். இருப்பும் சராசரி விலையும் உடனே மாறும்.",
        "'Smart reorder' திறந்து 'Fill the form' அழுத்தினால் அளவும் கடைசி விலையும் நிரப்பப்படும்."]),
    "runs": ("Production", [
        "Start a run: pick the product and number of batches.",
        "The plan box tells you how many batches pending orders need.",
        "Red flags mean a material or the yield went beyond the tolerance."],
        "உற்பத்தி", [
        "உற்பத்தி தொடங்க: பொருளையும் பேட்ச் எண்ணிக்கையையும் தேர்வு செய்யுங்கள்.",
        "நிலுவை ஆர்டர்களுக்கு எத்தனை பேட்ச் தேவை என்று திட்டப் பெட்டி சொல்லும்.",
        "சிவப்பு கொடி = வரம்பை மீறிய பயன்பாடு அல்லது குறைந்த உற்பத்தி."]),
    "run_new": ("Entering a run", [
        "Quantities are pre-filled from the recipe. Change them to what was really issued (oil in litres or ml, flour in kg or g).",
        "For pouches only type how many were damaged; used pouches = good packets + damaged.",
        "Type the number of good packets. Posting issues materials and adds finished goods with a batch number."],
        "உற்பத்தி பதிவு", [
        "அளவுகள் செய்முறையிலிருந்து நிரப்பப்படும். உண்மையில் பயன்படுத்தியதை மாற்றுங்கள் (எண்ணெய் லிட்டர்/மி.லி, மாவு கி.கி/கிராம்).",
        "பைகளுக்கு சேதமானவை மட்டும் உள்ளிடுங்கள்; பயன்பட்டவை = நல்ல பாக்கெட் + சேதம்.",
        "நல்ல பாக்கெட் எண்ணிக்கையை உள்ளிடுங்கள். பதிவு செய்தால் மூலப்பொருள் குறையும், தயாரிப்பு பேட்ச் எண்ணுடன் சேரும்."]),
    "run_detail": ("Run result", [
        "Planned vs actual for every material, with variance and flags.",
        "Add labour and gas for this run to get the true cost per packet.",
        "Wrong entry? Reverse the run and enter it again; both stay in the audit log."], None, None),
    "stock": ("Stock", ["Live balances from the stock ledger. Use an adjustment after a physical count, with a reason."], None, None),
    "trace": ("Batch trace & recall", [
        "Type or pick a batch number (it is printed on the packet and the challan).",
        "See which run and purchases it came from, and every shop that received it.",
        "Use 'Recall' to message each shop on WhatsApp."], None, None),
    "dashboard": ("Owner dashboard", [
        "Switch the period at the top. Hover any chart for exact numbers; 'Table' shows the raw figures.",
        "Pick a run in the run explorer to see where each rupee of a packet goes.",
        "'Share today' sends a one-message summary on WhatsApp."], None, None),
    "reports_index": ("Reports", ["Set the period, open a report, and download CSV, Excel or PDF for the accountant or auditor."], None, None),
    "settings": ("Settings", ["Company details and UPI ID print on every invoice.", "Download a backup regularly and keep it on a pen drive or Google Drive."], None, None),
}


def tips_for(endpoint, lang):
    h = HELP.get(endpoint)
    if not h:
        return None
    title, tips, ta_title, ta_tips = h
    if lang == "ta" and ta_tips:
        return {"title": ta_title, "tips": ta_tips}
    return {"title": title, "tips": tips}
