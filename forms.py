from flask_wtf import FlaskForm
from flask_wtf.file import FileAllowed, FileField, FileRequired
from wtforms import BooleanField, DecimalField, IntegerField, PasswordField, SelectField, StringField, TextAreaField
from wtforms.validators import DataRequired, Email, EqualTo, InputRequired, Length, NumberRange, Optional, ValidationError


class LoginForm(FlaskForm):
    email = StringField("Work email", validators=[DataRequired(), Email(), Length(max=254)])
    password = PasswordField("Password", validators=[DataRequired(), Length(min=8, max=256)])
    remember = BooleanField("Keep me signed in")


class RegistrationForm(FlaskForm):
    full_name = StringField("Full name", validators=[DataRequired(), Length(min=2, max=120)])
    email = StringField("Work email", validators=[DataRequired(), Email(), Length(max=254)])
    password = PasswordField("Password", validators=[DataRequired(), Length(min=10, max=256)])
    confirm_password = PasswordField("Confirm password", validators=[DataRequired(), EqualTo("password")])


class ProductForm(FlaskForm):
    sku = StringField("SKU", validators=[DataRequired(), Length(min=2, max=64)])
    name = StringField("Product name", validators=[DataRequired(), Length(min=2, max=180)])
    category = StringField("Category", validators=[DataRequired(), Length(min=2, max=100)])
    description = TextAreaField("Description", validators=[Optional(), Length(max=1000)])
    warehouse_id = SelectField("Warehouse", coerce=int, validators=[DataRequired()])
    supplier_id = SelectField("Supplier", coerce=int, validators=[Optional()])
    purchase_price = DecimalField("Purchase price", places=2, validators=[DataRequired(), NumberRange(min=0)])
    selling_price = DecimalField("Selling price", places=2, validators=[DataRequired(), NumberRange(min=0)])
    current_stock = IntegerField("Current stock", validators=[InputRequired(), NumberRange(min=0)])
    reorder_level = IntegerField("Reorder level", validators=[InputRequired(), NumberRange(min=0)])
    safety_stock = IntegerField("Safety stock", validators=[InputRequired(), NumberRange(min=0)])
    expiry_date = StringField("Expiry date", validators=[Optional(), Length(max=10)])


class MovementForm(FlaskForm):
    movement_type = SelectField("Movement", choices=[("receipt", "Stock receipt"), ("sale", "Sale / dispatch"), ("adjustment", "Inventory adjustment")], validators=[DataRequired()])
    quantity = IntegerField("Quantity", validators=[DataRequired(), NumberRange(min=1)])
    reference = StringField("Reference", validators=[Optional(), Length(max=100)])
    notes = TextAreaField("Notes", validators=[Optional(), Length(max=500)])


class DeleteForm(FlaskForm):
    pass


class SalesImportForm(FlaskForm):
    file = FileField("Retail sales CSV", validators=[FileRequired(), FileAllowed(["csv"], "Upload a CSV file.")])


class WarehouseForm(FlaskForm):
    name = StringField("Warehouse name", validators=[DataRequired(), Length(min=2, max=120)])
    code = StringField("Warehouse code", validators=[DataRequired(), Length(min=2, max=40)])
    location = StringField("City / location", validators=[DataRequired(), Length(min=2, max=180)])
    address = TextAreaField("Full address", validators=[DataRequired(), Length(max=500)])
    manager_name = StringField("Warehouse manager", validators=[DataRequired(), Length(min=2, max=120)])
    capacity_units = IntegerField("Capacity (units)", validators=[DataRequired(), NumberRange(min=1)])
    capacity_unit = StringField("Capacity unit", default="cases", validators=[DataRequired(), Length(max=24)])
    city = StringField("City", validators=[Optional(), Length(max=100)])
    state = StringField("State", validators=[Optional(), Length(max=100)])
    pincode = StringField("Pincode", validators=[Optional(), Length(max=20)])
    contact_number = StringField("Contact number", validators=[Optional(), Length(max=30)])


class TransferForm(FlaskForm):
    product_id = SelectField("Product", coerce=int, validators=[DataRequired()])
    from_warehouse_id = SelectField("From warehouse", coerce=int, validators=[DataRequired()])
    to_warehouse_id = SelectField("To warehouse", coerce=int, validators=[DataRequired()])
    quantity = IntegerField("Quantity", validators=[DataRequired(), NumberRange(min=1)])
    notes = TextAreaField("Notes", validators=[Optional(), Length(max=500)])


class SupplierForm(FlaskForm):
    name = StringField("Supplier name", validators=[DataRequired(), Length(min=2, max=160)])
    contact_name = StringField("Primary contact", validators=[DataRequired(), Length(min=2, max=120)])
    email = StringField("Email", validators=[Optional(), Email(), Length(max=254)])
    phone = StringField("Phone", validators=[Optional(), Length(max=30)])
    gst_number = StringField("GSTIN", validators=[Optional(), Length(max=32)])
    lead_time_days = IntegerField("Lead time (days)", validators=[DataRequired(), NumberRange(min=0, max=365)])
    rating = DecimalField("Supplier rating", places=1, validators=[Optional(), NumberRange(min=1, max=5)])


class CategoryForm(FlaskForm):
    name = StringField("Category name", validators=[DataRequired(), Length(min=2, max=100)])
    description = TextAreaField("Description", validators=[Optional(), Length(max=500)])


class ProductImageForm(FlaskForm):
    image = FileField("Product image", validators=[FileRequired(), FileAllowed(["png", "jpg", "jpeg", "webp"], "Upload a PNG, JPG, or WEBP image.")])


class OrderForm(FlaskForm):
    party_id = SelectField("Supplier", coerce=int, validators=[DataRequired()])
    warehouse_id = SelectField("Warehouse", coerce=int, validators=[DataRequired()])
    expected_date = StringField("Expected date", validators=[Optional(), Length(max=10)])
    customer_name = StringField("Customer", validators=[Optional(), Length(min=2, max=160)])
    notes = TextAreaField("Notes", validators=[Optional(), Length(max=500)])


class OrderItemForm(FlaskForm):
    product_id = SelectField("Product", coerce=int, validators=[DataRequired()])
    quantity = IntegerField("Quantity", validators=[DataRequired(), NumberRange(min=1)])
    unit_price = DecimalField("Unit price", places=2, validators=[DataRequired(), NumberRange(min=0)])
