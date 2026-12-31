import pandas as pd

from database import get_db, utcnow


REQUIRED = {
    "Date",
    "Invoice",
    "Product ID",
    "Product Name",
    "Category",
    "Warehouse",
    "Sales",
}


def _normalize(value):
    if value is None:
        return ""
    return str(value).strip().lower()


def import_sales_csv(path):

    frame = pd.read_csv(path)

    missing = REQUIRED - set(frame.columns)

    if missing:
        raise ValueError(
            "CSV is missing required columns: "
            + ", ".join(sorted(missing))
        )

    frame = frame.drop_duplicates().copy()

    frame["Date"] = pd.to_datetime(
        frame["Date"],
        errors="coerce"
    )

    frame = frame.dropna(
        subset=["Date", "Product ID", "Sales"]
    )

    defaults = {
        "Supplier": "",
        "Selling Price": 0,
        "Purchase Price": 0,
        "Discount": 0,
        "Promotion": 0,
        "Weather": "Clear",
        "Holiday": 0,
        "Festival": "",
        "Region": "",
        "Customer Rating": None,
        "Returned Quantity": 0,
    }

    for column, default in defaults.items():
        if column not in frame:
            frame[column] = default

    frame["Sales"] = (
        pd.to_numeric(
            frame["Sales"],
            errors="coerce"
        )
        .fillna(0)
        .clip(lower=0)
        .astype(int)
    )

    frame = frame[frame["Sales"] > 0]

    if len(frame) < 10000:
        raise ValueError(
            "The platform requires at least 10,000 valid sales rows "
            "for enterprise model training."
        )

    db = get_db()

    # =========================================================
    # WAREHOUSE MAPPING
    # =========================================================

    warehouse_rows = db.execute(
        """
        SELECT id, name, code
        FROM warehouses
        WHERE is_active = 1
        """
    ).fetchall()

    warehouses = {}

    for warehouse in warehouse_rows:

        if warehouse["name"]:
            warehouses[
                _normalize(warehouse["name"])
            ] = warehouse["id"]

        if warehouse["code"]:
            warehouses[
                _normalize(warehouse["code"])
            ] = warehouse["id"]

    mapped_warehouses = []
    invalid_warehouses = []

    for index, value in frame["Warehouse"].items():

        key = _normalize(value)

        warehouse_id = warehouses.get(key)

        if not key or warehouse_id is None:

            invalid_warehouses.append(
                f"row {index + 2}: {value!r}"
            )

        mapped_warehouses.append(warehouse_id)

    if invalid_warehouses:

        raise ValueError(
            "Warehouse validation failed. Unknown or missing "
            "warehouse values: "
            + "; ".join(invalid_warehouses[:20])
        )

    frame["warehouse_id"] = mapped_warehouses

    # =========================================================
    # PRODUCT MAPPING
    # =========================================================

    product_rows = db.execute(
        """
        SELECT id, sku
        FROM products
        WHERE sku IS NOT NULL
        """
    ).fetchall()

    products = {}

    for product in product_rows:

        sku = _normalize(product["sku"])

        if sku:
            products[sku] = product["id"]

    mapped_products = []
    invalid_products = []

    for index, value in frame["Product ID"].items():

        key = _normalize(value)

        product_id = products.get(key)

        if not key or product_id is None:

            invalid_products.append(
                (index, str(value).strip())
            )

        mapped_products.append(product_id)

    if invalid_products:

        unique_invalid = []

        for _, product_id in invalid_products:

            if product_id not in unique_invalid:
                unique_invalid.append(product_id)

        message = (
            "Product mapping failed. These Product IDs do not "
            "exist in Product Master: "
            + ", ".join(unique_invalid[:30])
        )

        if len(unique_invalid) > 30:
            message += (
                f" ... and {len(unique_invalid) - 30} more."
            )

        raise ValueError(message)

    frame["product_id"] = mapped_products

    # =========================================================
    # INSERT
    # =========================================================

    values = []
    skipped_duplicates = 0

    for _, row in frame.iterrows():

        transaction_date = (
            row["Date"]
            .date()
            .isoformat()
        )

        invoice = str(row["Invoice"])

        product_sku = str(row["Product ID"])

        warehouse_id = int(
            row["warehouse_id"]
        )

        duplicate = db.execute(
            """
            SELECT 1
            FROM sales_transactions
            WHERE invoice = ?
              AND product_sku = ?
              AND transaction_date = ?
              AND warehouse_id = ?
            """,
            (
                invoice,
                product_sku,
                transaction_date,
                warehouse_id,
            ),
        ).fetchone()

        if duplicate:

            skipped_duplicates += 1
            continue

        values.append(
            (
                transaction_date,
                invoice,
                int(row["product_id"]),
                product_sku,
                str(row["Product Name"]),
                str(row["Category"]),
                str(row["Warehouse"]),
                warehouse_id,
                str(row["Supplier"]),
                int(row["Sales"]),
                float(row["Selling Price"]),
                float(row["Purchase Price"]),
                float(row["Discount"]) / 100.0,
                int(bool(row["Promotion"])),
                str(row["Weather"]),
                int(bool(row["Holiday"])),
                str(row["Festival"]),
                str(row["Region"]),
                row["Customer Rating"],
                int(row["Returned Quantity"]),
                utcnow(),
            )
        )

    if values:

        db.executemany(
            """
            INSERT INTO sales_transactions (
                transaction_date,
                invoice,
                product_id,
                product_sku,
                product_name,
                category,
                warehouse,
                warehouse_id,
                supplier,
                quantity,
                unit_price,
                purchase_price,
                discount,
                promotion,
                weather,
                is_holiday,
                festival,
                region,
                customer_rating,
                returned_quantity,
                created_at
            )
            VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            )
            """,
            values,
        )

        db.commit()

    return {
        "rows": len(values),
        "columns": len(frame.columns),
        "skipped_duplicates": skipped_duplicates,
        "mapped_products": len(frame),
        "mapped_warehouses": len(frame),
    }