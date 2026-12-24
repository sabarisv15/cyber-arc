"""Generate small, clearly fictional sample evidence."""
import csv, datetime as dt, pathlib, openpyxl
from reportlab.pdfgen import canvas
from PIL import Image, ImageDraw, ImageFont
root = pathlib.Path(__file__).resolve().parent.parent / "sample-evidence"
a = root / "DEMO-CR-14-2026"; b = root / "DEMO-CR-09-2026"
a.mkdir(parents=True, exist_ok=True); b.mkdir(parents=True, exist_ok=True)
def w(p, rows):
    with p.open("w", newline="", encoding="utf-8") as f: csv.writer(f).writerows(rows)
V, S1, S2 = "9000000412", "9000000777", "9000000888"
cdr = [["Calling Number","Called Number","Call Date","Call Time","Duration","Call Type","IMEI","Cell ID"]]
for d, t, x, y, dur, typ in [("02/12/2026","19:04:11",S1,V,64,"IN"),("03/12/2026","09:48:02",S1,V,512,"IN"),("03/12/2026","10:09:47",S1,V,203,"IN"),
    ("03/12/2026","10:19:30",S1,V,188,"IN"),("03/12/2026","10:31:05",V,S1,12,"OUT"),("03/12/2026","11:02:55",V,"9000000100",95,"OUT"),
    ("03/12/2026","23:41:10",S1,S2,301,"OUT"),("04/12/2026","01:12:44",S2,S1,77,"IN"),("04/12/2026","08:30:00",V,"9000000101",41,"OUT"),("05/12/2026","02:05:19",S1,S2,129,"OUT")]:
    cdr.append([x, y, d, t, dur, typ, "000000000000017" if x == S1 else "000000000000025", "404-00-1001-2001"])
w(a / "cdr_9000000412.csv", cdr)
wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Statement"
ws.append(["Demo Bank (fictional) - Statement of Account"]); ws.append(["Account Number","990000001234","IFSC","DEMO0000001"]); ws.append([])
ws.append(["Txn Date","Txn Time","Narration","Debit","Credit","Balance","Account Number"])
bal = 250000
for d, t, n, dr, cr in [("01/12/2026","12:00:00","NEFT CR SAMPLE SALARY",0,40000),("03/12/2026","10:14:00","UPI/DR/600000000001/KYC UPDATE/demo.payee@upi",48000,0),
    ("03/12/2026","10:25:00","IMPS/DR/600000000002/SAMPLE TRADERS/990000000923",120000,0),("03/12/2026","16:05:00","ATM WDL SAMPLE BRANCH",2000,0),("05/12/2026","09:30:00","UPI/CR/600000000003/REFUND",0,500)]:
    bal += cr - dr; ws.append([d, t, n, dr or None, cr or None, bal, "990000001234"])
wb.save(a / "bank_statement_DemoBank_Dec.xlsx")
w(a / "caf_subscriber_sample.csv", [["Mobile Number","Subscriber Name","Father Name","Address","ID Type","ID Number","SIM Number","Activation Date","Operator","Circle"],
    [S1,"Test Subscriber Alpha","Test Parent Alpha","1 Sample Street, Nilavur (fictional)","SAMPLE ID","SAMPLE-0001","89000000000000000017","20/11/2026","Demo Telecom","Demo Circle"]])
# image-only scan, so it needs OCR
img = Image.new("RGB", (1240, 1754), "white"); d = ImageDraw.Draw(img); f = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 34)
for i, line in enumerate(["SAMPLE COMPLAINT - FICTIONAL, FOR TESTING ONLY","","Complainant: Test Complainant","Mobile: 9000000412","Date of incident: 03/12/2026","",
    "A caller said my bank KYC had expired.","I followed his instructions on the phone.","Money left my account twice that morning."]):
    d.text((110, 140 + i * 62), line, fill="black", font=f)
img.save(a / "complaint_scan.pdf", resolution=150)
c = canvas.Canvas(str(b / "caf_form_sample.pdf"))
for i, line in enumerate(["CUSTOMER APPLICATION FORM (FICTIONAL SAMPLE)","Mobile Number: 9000000888","Subscriber Name: Test Subscriber Beta","Father Name: Test Parent Beta",
    "Address: 2 Sample Road, Nilavur (fictional)","ID Type: SAMPLE ID","ID Number: SAMPLE-0002","ICCID: 89000000000000000025","Activation Date: 18/11/2026","Operator: Demo Telecom","Circle: Demo Circle"]):
    c.drawString(60, 780 - i * 24, line)
c.save()
(b / "io_note_sample.txt").write_text("FICTIONAL SAMPLE NOTE\nNumber 9000000888 was also called by 9000000777.\nFollow up with Demo Telecom.\n", encoding="utf-8")
w(b / "cdr_9000000888.csv", [cdr[0], [S2,S1,"06/12/2026","14:10:00",33,"OUT","000000000000025","404-00-1001-2002"], [S1,S2,"06/12/2026","14:20:00",240,"IN","000000000000017","404-00-1001-2002"]])
for p in root.rglob("*"):
    if p.is_file(): p.chmod(0o444)
