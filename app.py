# app.py
from logger_config import logger
import os
from decimal import Decimal
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, session, flash
from werkzeug.security import generate_password_hash, check_password_hash
import pymysql
from dotenv import load_dotenv

# ---------------------------
# Load environment variables
# ---------------------------
load_dotenv()

DB_HOST = os.getenv('DB_HOST')
DB_USER = os.getenv('DB_USER')
DB_PASS = os.getenv('DB_PASS')
DB_NAME = os.getenv('DB_NAME')
DB_PORT = int(os.getenv('DB_PORT', 3306))
FLASK_SECRET = os.getenv('FLASK_SECRET')

ADMIN_USER = os.getenv('ADMIN_USER')
ADMIN_PASS = os.getenv('ADMIN_PASS')

# ---------------------------
# Flask app
# ---------------------------
app = Flask(__name__)
app.secret_key = FLASK_SECRET

# ---------------------------
# Database pool
# ---------------------------
def get_db_conn():
    return pymysql.connect(
        host=DB_HOST,
        user=DB_USER,
        password=DB_PASS,
        database=DB_NAME,
        port=DB_PORT,
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=False
    )
# ---------------------------
# Helpers
# ---------------------------
def fetch_all_products():
    conn = get_db_conn()
    cur = conn.cursor()
    cur.execute("SELECT * FROM products ORDER BY created_at DESC")
    rows = cur.fetchall()
    cur.close()
    conn.close()
    return rows

def fetch_product(pid):
    conn = get_db_conn()
    cur = conn.cursor()
    cur.execute("SELECT * FROM products WHERE id = %s", (pid,))
    row = cur.fetchone()
    cur.close()
    conn.close()
    return row

# ---------------------------
# Context processor for cart count
# ---------------------------
@app.context_processor
def inject_cart_count():
    cart = session.get('cart', {})
    count = sum(cart.values()) if isinstance(cart, dict) else 0
    return dict(cart_count=count)

# ---------------------------
# Admin authentication decorator
# ---------------------------
def admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not session.get("admin_logged_in"):
            flash("Please login as admin.", "error")
            return redirect(url_for("admin_login"))
        return f(*args, **kwargs)
    return wrapper

# ---------------------------
# ROUTES - PUBLIC
# ---------------------------
@app.route('/')
def index():
    products = fetch_all_products()
    admin_mode = session.get('admin_logged_in', False)
    return render_template('index.html', products=products, admin_mode=admin_mode)

@app.route('/product/<int:pid>')
def product_detail(pid):
    product = fetch_product(pid)
    if not product:
        flash('Product not found', 'error')
        return redirect(url_for('index'))
    return render_template('product.html', product=product)

# ---------------------------
# CART ROUTES
# ---------------------------
@app.route('/cart/add', methods=['POST'])
def add_to_cart():
    try:
        pid = int(request.form.get('product_id'))
        qty = int(request.form.get('quantity', 1))
    except:
        flash('Invalid input', 'error')
        return redirect(url_for('index'))

    product = fetch_product(pid)
    if not product:
        flash('Product not found', 'error')
        return redirect(url_for('index'))

    if qty <= 0:
        qty = 1

    cart = session.get('cart', {})
    cart[str(pid)] = cart.get(str(pid), 0) + qty
    session['cart'] = cart
    flash(f"Added {qty} × {product['name']} to cart", 'success')

    return redirect(request.form.get('next') or url_for('index'))

@app.route('/cart')
def view_cart():
    cart = session.get('cart', {})
    items = []
    total = Decimal('0.00')

    if cart:
        conn = get_db_conn()
        cur = conn.cursor()

        ids = tuple(int(k) for k in cart.keys()) if cart else ()
        if len(ids) > 0:
            format_ids = ','.join(['%s'] * len(ids))
            cur.execute(f"SELECT * FROM products WHERE id IN ({format_ids})", ids)
            products = {row['id']: row for row in cur.fetchall()}
        else:
            products = {}

        cur.close()
        conn.close()

        for pid_str, qty in cart.items():
            pid = int(pid_str)
            if pid not in products:
                continue
            product = products[pid]
            price = Decimal(str(product['price']))
            subtotal = price * qty
            total += subtotal
            items.append({'product': product, 'quantity': qty, 'subtotal': subtotal})

    return render_template('cart.html', items=items, total=total)

@app.route('/cart/update', methods=['POST'])
def update_cart():
    cart = {}
    for key, value in request.form.items():
        if key.startswith('qty_'):
            pid = key.split('_', 1)[1]
            try:
                qty = int(value)
            except:
                qty = 0
            if qty > 0:
                cart[pid] = qty
    session['cart'] = cart
    flash("Cart updated", "success")
    return redirect(url_for('view_cart'))

@app.route('/customer/signup', methods=['GET', 'POST'])
@app.route('/signup', methods=['GET', 'POST'])
def customer_signup():
    next_page = request.args.get('next')  # only for checkout

    if request.method == 'POST':
        name = request.form.get('name')
        email = request.form.get('email')
        password = request.form.get('password')

        logger.info(f"Signup attempt for email: {email}")

        if not email or not password or not name:
            flash("Please fill all fields", "error")
            return redirect(url_for('customer_signup'))

        conn = get_db_conn()
        cur = conn.cursor()

        try:
            # check existing email
            cur.execute("SELECT id FROM users WHERE email=%s", (email,))
            exist = cur.fetchone()

            if exist:
                logger.warning(f"Signup failed – email exists: {email}")
                flash("Email already exists!", "error")
                return redirect(url_for('customer_signup'))

            # create account
            hashed = generate_password_hash(password)
            cur.execute(
                "INSERT INTO users (name, email, password) VALUES (%s, %s, %s)",
                (name, email, hashed)
            )
            conn.commit()

            logger.info(f"User account created: {email}")
            flash("Account created! Please login.", "success")

            # redirect to login
            if next_page == 'checkout':
                return redirect(url_for('customer_login', next='checkout'))

            return redirect(url_for('customer_login'))

        except Exception as e:
            conn.rollback()
            logger.error(f"Signup DB error: {e}", exc_info=True)
            flash("Database error. Please try again.", "error")
            return redirect(url_for('customer_signup'))

        finally:
            cur.close()
            conn.close()

    return render_template('signup.html')

@app.route('/customer/login', methods=['GET', 'POST'])
@app.route('/login', methods=['GET', 'POST'])
def customer_login():
    next_page = request.args.get('next')  # do NOT default

    if request.method == 'POST':
        email = request.form.get('email')
        password = request.form.get('password')

        logger.info(f"Login attempt for email: {email}")

        conn = get_db_conn()
        cur = conn.cursor()

        try:
            cur.execute("SELECT * FROM users WHERE email=%s", (email,))
            user = cur.fetchone()

            if not user or not check_password_hash(user['password'], password):
                logger.warning(f"Login failed for email: {email}")
                flash("Invalid email or password", "error")
                return redirect(url_for('customer_login'))

            # login success
            session['customer_logged_in'] = True
            session['customer_name'] = user.get('name')
            session['customer_email'] = user.get('email')
            session['customer_id'] = user.get('id')
            session['user_id'] = user.get('id')  # legacy

            logger.info(f"User logged in: {email}")
            flash("Logged in successfully!", "success")

            if next_page == 'checkout':
                return redirect(url_for('checkout'))

            return redirect(url_for('index'))

        except Exception as e:
            logger.error(f"Login DB error: {e}", exc_info=True)
            flash("Login failed. Please try again.", "error")
            return redirect(url_for('customer_login'))

        finally:
            cur.close()
            conn.close()

    return render_template('login.html')


@app.route('/customer/logout')
@app.route('/logout')
def customer_logout():
    # Remove only customer keys (preserve admin separately)
    session.pop('customer_logged_in', None)
    session.pop('customer_name', None)
    session.pop('customer_email', None)
    session.pop('customer_id', None)
    session.pop('user_id', None)
    logger.info(f"User logged out")
    flash("Logged out.", "success")
    return redirect(url_for('index'))

# ---------------------------
# CHECKOUT (requires login)
# ---------------------------
@app.route('/checkout', methods=['GET', 'POST'])
def checkout():
    # Require login
    if not session.get('customer_logged_in'):
        flash("Please login to continue checkout.", "error")
        return redirect(url_for('customer_login', next='checkout'))

    if request.method == 'GET':
        return render_template('checkout.html')

    # POST: process order
    name = request.form.get('name')
    email = request.form.get('email')
    address = request.form.get('address')
    city = request.form.get('city')
    zip_code = request.form.get('zip_code')
    card_number = request.form.get('card_number')
    card_expiry = request.form.get('card_expiry')
    card_cvv = request.form.get('card_cvv')

    cart = session.get('cart', {})
    if not cart:
        flash('Cart empty', 'error')
        return redirect(url_for('index'))

    conn = get_db_conn()
    cur = conn.cursor()

    try:
        user_id = session.get('customer_id')
        logger.info(f"Checkout started | User ID: {user_id}")

        # Save email for My Orders
        session["customer_email"] = email

        # Lock product rows safely
        ids = tuple(int(k) for k in cart.keys())
        if not ids:
            flash("Cart empty", "error")
            return redirect(url_for('view_cart'))

        format_ids = ','.join(['%s'] * len(ids))
        cur.execute(
            f"SELECT id, price, stock FROM products WHERE id IN ({format_ids}) FOR UPDATE",
            ids
        )
        rows = cur.fetchall()
        if not rows:
            flash("Some products not found", "error")
            return redirect(url_for('view_cart'))

        # Build products dict safely
        products = {row['id']: {'price': row['price'], 'stock': row['stock']} for row in rows}

        total = Decimal('0.00')
        for pid_str, qty in cart.items():
            pid = int(pid_str)
            if pid not in products:
                flash(f"Product ID {pid} not found", "error")
                return redirect(url_for('view_cart'))

            price = Decimal(str(products[pid]['price']))
            total += price * qty

        # Insert order
        cur.execute(
            """INSERT INTO orders
               (user_id, total, name, email, address, city, zip_code,
                card_number, card_expiry, card_cvv)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (user_id, str(total), name, email, address, city,
             zip_code, card_number, card_expiry, card_cvv)
        )
        order_id = cur.lastrowid

        # Insert order items + update stock
        for pid_str, qty in cart.items():
            pid = int(pid_str)
            price = Decimal(str(products[pid]['price']))

            cur.execute(
                "INSERT INTO order_items (order_id, product_id, quantity, price) "
                "VALUES (%s, %s, %s, %s)",
                (order_id, pid, qty, str(price))
            )

            cur.execute(
                "UPDATE products SET stock = stock - %s WHERE id = %s",
                (qty, pid)
            )

        conn.commit()

        logger.info(
            f"Order placed successfully | Order ID: {order_id} | "
            f"User ID: {user_id} | Total: {total}"
        )

        session.pop('cart', None)
        flash(f"Order placed! Order ID: {order_id}", "success")
        return redirect(url_for('index'))

    except Exception as e:
        conn.rollback()
        logger.error(
            f"Checkout failed | User ID: {user_id} | Error: {e}",
            exc_info=True
        )
        flash("Order failed. Please try again.", "error")
        return redirect(url_for('view_cart'))

    finally:
        cur.close()
        conn.close()
        
# ---------------------------
# MY ORDERS (customer)
# ---------------------------
@app.route('/my-orders')
def my_orders():
    # require customer email in session
    email = session.get('customer_email')
    if not email:
        flash("Please login to view your orders.", "error")
        return redirect(url_for('customer_login'))

    conn = get_db_conn()
    cur = conn.cursor()

    cur.execute("""
        SELECT id, total, name, email, address, city, zip_code, created_at
        FROM orders WHERE email = %s ORDER BY created_at DESC
    """, (email,))
    orders = cur.fetchall()

    # attach items to each order
    for order in orders:
        cur.execute("""
            SELECT oi.quantity, oi.price, p.name AS product_name
            FROM order_items oi
            JOIN products p ON oi.product_id = p.id
            WHERE oi.order_id = %s
        """, (order['id'],))
        items = cur.fetchall()
        order['items'] = items

    cur.close()
    conn.close()

    return render_template('my_orders.html', orders=orders)

# ---------------------------
# ADMIN AUTH
# ---------------------------
@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        logger.info("Admin login attempt")
        if username == ADMIN_USER and password == ADMIN_PASS:
            session['admin_logged_in'] = True
            logger.info("Admin logged in successfully")
            flash("Welcome Admin!", "success")
            return redirect(url_for('admin_dashboard'))
        flash("Invalid credentials", "error")
        return redirect(url_for('admin_login'))
    return render_template('admin_login.html')

@app.route('/admin/logout')
def admin_logout():
    session.pop('admin_logged_in', None)
    flash("Logged out", "success")
    return redirect(url_for('index'))

# ---------------------------
# ADMIN DASHBOARD / ORDERS
# ---------------------------
@app.route('/admin')
@admin_required
def admin_dashboard():
    conn = get_db_conn()
    cur = conn.cursor()

    cur.execute("SELECT COUNT(*) AS total_products FROM products")
    total_products = cur.fetchone()['total_products']

    cur.execute("SELECT COUNT(*) AS total_orders FROM orders")
    total_orders = cur.fetchone()['total_orders']

    cur.execute("""
        SELECT id, total, name, email, created_at
        FROM orders ORDER BY created_at DESC LIMIT 10
    """)
    recent_orders = cur.fetchall()

    cur.close()
    conn.close()

    return render_template('admin_dashboard.html',
                           total_products=total_products,
                           total_orders=total_orders,
                           recent_orders=recent_orders)

@app.route('/admin/orders')
@admin_required
def admin_orders():
    conn = get_db_conn()
    cur = conn.cursor()

    cur.execute("""
        SELECT id, total, name, email, address, city, zip_code, created_at
        FROM orders ORDER BY created_at DESC
    """)
    orders = cur.fetchall()

    # attach items to each order
    for order in orders:
        cur.execute("""
            SELECT oi.quantity, oi.price, p.name AS product_name
            FROM order_items oi
            JOIN products p ON oi.product_id = p.id
            WHERE oi.order_id = %s
        """, (order['id'],))
        items = cur.fetchall()
        order['items'] = items

    cur.close()
    conn.close()
    return render_template('admin_orders.html', orders=orders)

# ---------------------------
# ADMIN -view users
# ---------------------------

@app.route('/admin/users')
@admin_required
def admin_users():
    conn = get_db_conn()
    cur = conn.cursor()

    cur.execute("SELECT id, name, email, created_at FROM users ORDER BY created_at DESC")
    users = cur.fetchall()

    cur.close()
    conn.close()

    return render_template('admin_users.html', users=users)

# ---------------------------
# ADMIN - delete user
# ---------------------------
@app.route('/admin/users/delete/<int:user_id>', methods=['POST'])
@admin_required
def delete_user(user_id):
    conn = None
    cur = None

    try:
        conn = get_db_conn()
        cur = conn.cursor()

        logger.warning(f"Admin deleting user ID: {user_id}")

        # Delete user's order items first
        cur.execute(
            "DELETE FROM order_items WHERE order_id IN (SELECT id FROM orders WHERE user_id = %s)",
            (user_id,)
        )

        # Delete user's orders
        cur.execute(
            "DELETE FROM orders WHERE user_id = %s",
            (user_id,)
        )

        # Delete user account
        cur.execute(
            "DELETE FROM users WHERE id = %s",
            (user_id,)
        )

        conn.commit()
        flash("User deleted successfully", "success")
        logger.info(f"User ID {user_id} deleted successfully")

    except Exception as e:
        if conn:
            conn.rollback()
        logger.error(f"Error deleting user ID {user_id}: {e}")
        flash("Error deleting user: " + str(e), "error")

    finally:
        if cur:
            cur.close()
        if conn:
            conn.close()

    return redirect(url_for('admin_users'))



# ---------------------------
# ADMIN - PRODUCTS CRUD (admin only)
# ---------------------------
@app.route('/product/add', methods=['POST'])
@admin_required
def add_product():
    name = request.form.get('name')
    description = request.form.get('description')
    image = request.form.get('image')
    try:
        price = Decimal(request.form.get('price', '0.00'))
    except:
        price = Decimal('0.00')
    try:
        stock = int(request.form.get('stock', 0))
    except:
        stock = 0

    conn = get_db_conn()
    cur = conn.cursor()
    try:
        cur.execute("INSERT INTO products (name,description,price,stock,image) VALUES (%s,%s,%s,%s,%s)",
                    (name, description, str(price), stock, image))
        conn.commit()
        logger.info(f"Admin added product: {name}")
        flash("Product added!", "success")
    except Exception as e:
        conn.rollback()
        flash("Error: " + str(e), "error")
    cur.close()
    conn.close()
    return redirect(url_for('admin_dashboard'))

@app.route('/product/edit/<int:pid>', methods=['GET', 'POST'])
@admin_required
def edit_product(pid):
    if request.method == 'GET':
        product = fetch_product(pid)
        if not product:
            flash("Product not found", "error")
            return redirect(url_for('admin_dashboard'))
        return render_template('edit_product.html', product=product)

    name = request.form.get('name')
    description = request.form.get('description')
    image = request.form.get('image')
    try:
        price = Decimal(request.form.get('price', '0.00'))
    except:
        price = Decimal('0.00')
    try:
        stock = int(request.form.get('stock', 0))
    except:
        stock = 0

    conn = get_db_conn()
    cur = conn.cursor()
    try:
        cur.execute("UPDATE products SET name=%s,description=%s,price=%s,stock=%s,image=%s WHERE id=%s",
                    (name, description, str(price), stock, image, pid))
        conn.commit()
        flash("Updated!", "success")
    except Exception as e:
        conn.rollback()
        flash("Error: " + str(e), "error")
    cur.close()
    conn.close()
    return redirect(url_for('admin_dashboard'))

@app.route('/product/delete/<int:pid>', methods=['POST'])
@admin_required
def delete_product(pid):
    conn = get_db_conn()
    cur = conn.cursor()
    try:
        cur.execute("DELETE FROM products WHERE id=%s", (pid,))
        conn.commit()
        logger.warning(f"Admin deleted product ID: {pid}")
        flash("Product deleted", "success")
    except Exception as e:
        conn.rollback()
        flash("Error: " + str(e), "error")
    cur.close()
    conn.close()
    return redirect(url_for('admin_dashboard'))

# ---------------------------
# RUN APP
# ---------------------------
if __name__ == '__main__':
    app.run(debug=True)
