import io
from datetime import date

import pandas as pd
from fpdf import FPDF

from database import get_db


def inventory_frame():
    rows = get_db().execute("""
        SELECT p.sku,p.name,p.category,w.name AS warehouse,
               MAX(sl.on_hand-sl.reserved-sl.damaged-sl.expired,0) AS current_stock,
               sl.on_hand,sl.reserved,sl.damaged,sl.expired,
               p.reorder_level,p.safety_stock,p.purchase_price,p.selling_price,
               MAX(sl.on_hand-sl.reserved-sl.damaged-sl.expired,0)*MAX(p.purchase_price,0) AS inventory_value
        FROM stock_levels sl JOIN products p ON p.id=sl.product_id
        JOIN warehouses w ON w.id=sl.warehouse_id
        WHERE p.is_active=1 ORDER BY p.name,w.name
    """).fetchall()
    return pd.DataFrame([dict(r) for r in rows])


def csv_report():
    return inventory_frame().to_csv(index=False).encode("utf-8")


def excel_report():
    stream=io.BytesIO()
    with pd.ExcelWriter(stream, engine="openpyxl") as writer:
        inventory_frame().to_excel(writer,index=False,sheet_name="Inventory")
        pd.read_sql_query("SELECT * FROM sales_transactions ORDER BY transaction_date DESC",get_db()).to_excel(writer,index=False,sheet_name="Sales history")
    stream.seek(0); return stream


def pdf_report():
    frame=inventory_frame(); pdf=FPDF(); pdf.add_page(); pdf.set_font("Helvetica", "B", 18); pdf.cell(0,12,"RetailIQ Inventory Report",new_x="LMARGIN",new_y="NEXT"); pdf.set_font("Helvetica",size=10); pdf.cell(0,7,f"Generated {date.today().isoformat()}",new_x="LMARGIN",new_y="NEXT"); pdf.ln(5); pdf.set_font("Helvetica","B",9)
    for heading,width in [("SKU",28),("Product",60),("Stock",20),("Reorder",23),("Value",35)]: pdf.cell(width,7,heading,border=1)
    pdf.ln(); pdf.set_font("Helvetica",size=8)
    for _,row in frame.head(100).iterrows():
        for value,width in [(str(row.sku)[:15],28),(str(row.name)[:34],60),(str(row.current_stock),20),(str(row.reorder_level),23),(f"INR {row.inventory_value:,.2f}",35)]: pdf.cell(width,6,value,border=1)
        pdf.ln()
    return bytes(pdf.output())
