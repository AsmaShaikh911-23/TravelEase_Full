from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify
import razorpay
import mysql.connector
from mysql.connector import Error
import os
from dotenv import load_dotenv
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
import google.generativeai as genai
from datetime import datetime, timedelta
import requests
from flask_caching import Cache

# Initialize environment
load_dotenv()

# Initialize Flask app
app = Flask(__name__)
app.secret_key = os.getenv('FLASK_SECRET', 'supersecretkey')
cache = Cache(config={'CACHE_TYPE': 'SimpleCache'})

# After app initialization
cache.init_app(app)
app.config['SESSION_PERMANENT'] = False  # Sessions expire when browser closes
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(minutes=30)  # Optional timeout
# Database Configuration
DB_CONFIG = {
    'host': os.getenv('DB_HOST', 'localhost'),
    'user': os.getenv('DB_USER', 'root'),
    'password': os.getenv('DB_PASS', ''),
    'database': os.getenv('DB_NAME', 'travelease')
}

# Initialize Gemini
genai.configure(api_key=os.getenv('GEMINI_API_KEY'))
RAZORPAY_KEY_ID = os.getenv('RAZORPAY_KEY_ID')
RAZORPAY_KEY_SECRET = os.getenv('RAZORPAY_KEY_SECRET')
razorpay_client = razorpay.Client(auth=(RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET))

# Currency Converter API
EXCHANGE_RATE_API_KEY = os.getenv('EXCHANGE_RATE_API_KEY')
EXCHANGE_RATE_URL = "https://v6.exchangerate-api.com/v6/"

def get_db_connection():
    return mysql.connector.connect(**DB_CONFIG)

def init_db():
    conn = get_db_connection()
    cur = conn.cursor()
    
    # Create users table if not exists
    cur.execute('''
        CREATE TABLE IF NOT EXISTS users2 (
            id INT AUTO_INCREMENT PRIMARY KEY,
            name VARCHAR(100) NOT NULL,
            email VARCHAR(100) NOT NULL UNIQUE,
            phone VARCHAR(15) NOT NULL,
            password VARCHAR(100) NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Create bookings table if not exists
    cur.execute('''
        CREATE TABLE IF NOT EXISTS bookings (
            id INT AUTO_INCREMENT PRIMARY KEY,
            user_id INT NOT NULL,
            booking_type VARCHAR(20) NOT NULL,
            service_name VARCHAR(100) NOT NULL,
            from_location VARCHAR(100) NOT NULL,
            to_location VARCHAR(100),
            departure_date DATE,
            price DECIMAL(10,2) NOT NULL,
            payment_id VARCHAR(100),
            payment_status VARCHAR(20),
            booking_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users2(id)
        )
    ''')
    conn.commit()
    cur.close()
    conn.close()

init_db()

# Gemini Helper Function
def ask_gemini(prompt):
    try:
        model = genai.GenerativeModel('gemini-1.5-flash')
        response = model.generate_content(
            prompt,
            generation_config={
                "temperature": 0.7,
                "max_output_tokens": 2000,
            }
        )
        return response.text
    except Exception as e:
        return f"Gemini API Error: {str(e)}"

# Currency Converter Function
def convert_currency(amount, from_currency, to_currency):
    if from_currency == to_currency:
        return amount
    
    try:
        url = f"{EXCHANGE_RATE_URL}{EXCHANGE_RATE_API_KEY}/pair/{from_currency}/{to_currency}/{amount}"
        response = requests.get(url)
        data = response.json()
        
        if response.status_code == 200 and data.get('result') == 'success':
            return data['conversion_result']
        else:
            app.logger.error(f"Currency conversion failed: {data.get('error-type', 'Unknown error')}")
            return None
    except Exception as e:
        app.logger.error(f"Currency conversion error: {str(e)}")
        return None

# Sample Data
SAMPLE_DATA = {
    'flights': [
        {"name": "IndiGo", "time": "06:45", "price": "4299"},
        {"name": "Air India", "time": "08:00", "price": "5100"},
        {"name": "Vistara", "time": "07:00", "price": "4800"}
    ],
    'buses': [
        {"name": "Volvo AC", "time": "20:00", "price": "1299"},
        {"name": "Sleeper", "time": "22:30", "price": "899"},
        {"name": "Luxury", "time": "18:00", "price": "1599"}
    ],
    'trains': [
        {"name": "Rajdhani Express", "number": "12951", "price": "2345"},
        {"name": "Shatabdi", "number": "12009", "price": "1850"}
    ],
    'cabs': [
        {"type": "Sedan", "provider": "Ola", "price": "1200"},
        {"type": "SUV", "provider": "Uber", "price": "1500"}
    ],
    'hotels': [
        {"name": "Taj Mahal Palace", "price": "12000"},
        {"name": "Trident Nariman Point", "price": "8500"}
    ]
}

# Rate Limiter
limiter = Limiter(
    app=app,
    key_func=get_remote_address,
    default_limits=["5 per minute"]
)

def price_to_paise(price_str):
    """Convert price string to paise (Razorpay requires amount in paise)"""
    try:
        # Remove all non-numeric characters
        clean_str = ''.join(c for c in str(price_str) if c.isdigit() or c == '.')
        amount = float(clean_str)
        return int(amount * 100)  # Convert to paise
    except (ValueError, AttributeError):
        return 0

# Routes
@app.route('/')
def index():
    # Clear any existing session if not logged in
    if 'user_id' not in session:
        session.clear()
    return render_template('index.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        name = request.form['name']
        email = request.form['email']
        phone = request.form['phone']
        password = request.form['password']
        
        conn = get_db_connection()
        cur = conn.cursor()
        try:
            cur.execute('INSERT INTO users2 (name,email,phone,password) VALUES (%s,%s,%s,%s)', 
                       (name, email, phone, password))
            conn.commit()
            flash('Registered successfully. Please login.', 'success')
            return redirect(url_for('login'))
        except Error as e:
            conn.rollback()
            flash(f'Error: {str(e)}', 'danger')
        finally:
            cur.close()
            conn.close()
    return render_template('register.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form['email']
        password = request.form['password']
        
        conn = get_db_connection()
        cur = conn.cursor(dictionary=True)
        cur.execute('SELECT * FROM users2 WHERE email=%s AND password=%s', (email, password))
        user = cur.fetchone()
        cur.close()
        conn.close()
        
        if user:
            session['user_id'] = user['id']
            session['user_name'] = user['name']
            return redirect(url_for('dashboard'))
        else:
            flash('Invalid credentials', 'danger')
    return render_template('login.html')
@app.before_request
def clear_session_if_invalid():
    # Clear session if user_id exists but is invalid
    if 'user_id' in session:
        try:
            conn = get_db_connection()
            cur = conn.cursor()
            cur.execute('SELECT id FROM users2 WHERE id = %s', (session['user_id'],))
            if not cur.fetchone():
                session.clear()
        except Exception as e:
            app.logger.error(f"Session validation error: {str(e)}")
            session.clear()
        finally:
            if 'cur' in locals(): cur.close()
            if 'conn' in locals(): conn.close()
@app.after_request
def add_header(response):
    if 'user_id' not in session:
        response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, post-check=0, pre-check=0, max-age=0'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '-1'
    return response

@app.route('/dashboard')
def dashboard():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    return render_template('dashboard.html')

@app.route('/profile')
def profile():
    # Check if user is actually logged in
    if 'user_id' not in session:
        flash('Please login to view your profile', 'warning')
        return redirect(url_for('login'))
    
    try:
        conn = get_db_connection()
        cur = conn.cursor(dictionary=True)
        
        # Get user info - handle case where created_at might be None
        cur.execute('''
            SELECT id, name, email, phone, 
                   COALESCE(DATE_FORMAT(created_at, '%%d %%b %%Y'), 'Not available') as created_at_formatted
            FROM users2 
            WHERE id = %s
        ''', (session['user_id'],))
        user = cur.fetchone()
        
        if not user:
            flash('User account not found', 'danger')
            session.clear()  # Clear invalid session
            return redirect(url_for('login'))
            
        # Get bookings
        cur.execute('''
            SELECT * FROM bookings
            WHERE user_id = %s
            ORDER BY booking_date DESC
        ''', (session['user_id'],))
        
        bookings = cur.fetchall()
        total_spent = sum(float(booking['price']) for booking in bookings) if bookings else 0.00
        
        return render_template('profile.html',
                           user=user,
                           bookings=bookings,
                           total_spent=total_spent)
        
    except Exception as e:
        app.logger.error(f"Profile error: {str(e)}")
        flash('Error loading profile data', 'danger')
        return redirect(url_for('dashboard'))
    finally:
        if 'cur' in locals(): cur.close()
        if 'conn' in locals(): conn.close()

@app.route('/logout')
def logout():
    session.clear()  # Completely wipe the session
    flash('You have been logged out successfully.', 'success')
    return redirect(url_for('index'))

# Currency Converter Route
@app.route('/convert-currency', methods=['POST'])
def currency_converter():
    if 'user_id' not in session:
        return jsonify({'error': 'Unauthorized'}), 401
    
    try:
        data = request.get_json()
        amount = float(data['amount'])
        from_currency = data['from_currency']
        to_currency = data['to_currency']
        
        converted_amount = convert_currency(amount, from_currency, to_currency)
        
        if converted_amount is not None:
            return jsonify({
                'success': True,
                'converted_amount': round(converted_amount, 2),
                'currency': to_currency
            })
        else:
            return jsonify({
                'success': False,
                'error': 'Currency conversion failed'
            }), 400
            
    except Exception as e:
        app.logger.error(f"Currency conversion error: {str(e)}")
        return jsonify({
            'success': False,
            'error': 'Invalid request data'
        }), 400

# Payment Routes
@app.route('/payment', methods=['POST'])
def payment():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    # Validate all required fields
    required_fields = ['booking_type', 'service_name', 'price']
    if not all(field in request.form for field in required_fields):
        flash('Missing booking information', 'danger')
        return redirect(url_for('profile'))
    
    price_str = request.form.get('price')
    amount = price_to_paise(price_str)
    
    if amount <= 0:
        app.logger.error(f"Invalid price conversion: {price_str} -> {amount}")
        flash('Invalid amount for payment. Please check the price and try again.', 'danger')
        return redirect(url_for('profile'))
    
    # Create Razorpay order
    payment_data = {
        'amount': amount,
        'currency': 'INR',
        'receipt': f"booking_{session['user_id']}_{datetime.now().strftime('%Y%m%d%H%M%S')}",
        'payment_capture': '1',
        'notes': {
            'booking_type': request.form.get('booking_type'),
            'service_name': request.form.get('service_name')
        }
    }
    
    try:
        order = razorpay_client.order.create(data=payment_data)
        
        # Store booking details in session temporarily
        session['pending_booking'] = {
            'user_id': session['user_id'],
            'booking_type': request.form.get('booking_type'),
            'service_name': request.form.get('service_name'),
            'from_location': request.form.get('from_location', ''),
            'to_location': request.form.get('to_location', ''),
            'departure_date': request.form.get('departure_date', ''),
            'price': price_str,
            'razorpay_order_id': order['id']
        }
        
        return render_template('payment.html', 
                             order=order,
                             key_id=RAZORPAY_KEY_ID,
                             user_name=session['user_name'],
                             booking_type=request.form.get('booking_type'),
                             service_name=request.form.get('service_name'),
                             price=price_str)
    
    except Exception as e:
        app.logger.error(f"Razorpay error: {str(e)}")
        flash('Payment gateway error. Please try again.', 'danger')
        return redirect(url_for('profile'))

@app.route('/payment-success', methods=['POST'])
def payment_success():
    if 'user_id' not in session or 'pending_booking' not in session:
        return redirect(url_for('login'))
    
    # Verify payment signature
    params_dict = {
        'razorpay_order_id': request.form['razorpay_order_id'],
        'razorpay_payment_id': request.form['razorpay_payment_id'],
        'razorpay_signature': request.form['razorpay_signature']
    }
    
    conn = None
    try:
        # 1. Verify signature
        razorpay_client.utility.verify_payment_signature(params_dict)
        
        # 2. Verify payment status
        payment = razorpay_client.payment.fetch(params_dict['razorpay_payment_id'])
        if payment['status'] != 'captured':
            raise Exception(f"Payment not captured. Status: {payment['status']}")
        
        # 3. Database operations
        conn = get_db_connection()
        cur = conn.cursor()
        
        booking_data = {
            'user_id': session['pending_booking']['user_id'],
            'booking_type': session['pending_booking']['booking_type'],
            'service_name': session['pending_booking']['service_name'],
            'from_location': session['pending_booking']['from_location'],
            'to_location': session['pending_booking']['to_location'],
            'departure_date': session['pending_booking']['departure_date'],
            'price': session['pending_booking']['price'],
            'payment_id': params_dict['razorpay_payment_id'],
            'payment_status': 'completed'
        }
        
        cur.execute('''
            INSERT INTO bookings 
            (user_id, booking_type, service_name, from_location, to_location, 
             departure_date, price, payment_id, payment_status)
            VALUES (%(user_id)s, %(booking_type)s, %(service_name)s, %(from_location)s, 
                    %(to_location)s, %(departure_date)s, %(price)s, %(payment_id)s, %(payment_status)s)
        ''', booking_data)
        
        conn.commit()
        
        # Clear cache for user bookings
        cache_key = f"user_bookings_{session['user_id']}"
        cache.delete(cache_key)
        
        flash(f"{booking_data['booking_type'].capitalize()} booking confirmed! Payment ID: {params_dict['razorpay_payment_id']}", 'success')
        return redirect(url_for('profile'))
        
    except Exception as e:
        if conn: conn.rollback()
        app.logger.error(f"Payment verification failed: {str(e)}")
        flash('Payment verification failed. Please contact support.', 'danger')
        return redirect(url_for('profile'))
    finally:
        if conn: conn.close()
        session.pop('pending_booking', None)

@app.route('/payment-failure')
def payment_failure():
    flash('Payment was not completed. Please try again.', 'danger')
    return redirect(url_for('profile'))
@limiter.limit("10 per minute")
@app.route('/verify-payment', methods=['POST'])
def verify_payment():
    if 'user_id' not in session:
        return jsonify({'success': False, 'error': 'Unauthorized'}), 401
    
    try:
        data = request.get_json()
        razorpay_client.utility.verify_payment_signature({
            'razorpay_order_id': data['razorpay_order_id'],
            'razorpay_payment_id': data['razorpay_payment_id'],
            'razorpay_signature': data['razorpay_signature']
        })
        
        payment = razorpay_client.payment.fetch(data['razorpay_payment_id'])
        if payment['status'] == 'captured':
            return jsonify({'success': True})
        
        return jsonify({'success': False, 'error': 'Payment not captured'}), 400
        
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 400


# Booking Routes
@app.route('/book-flight', methods=['GET', 'POST'])
def book_flight():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    if request.method == 'POST':
        if 'confirm_booking' in request.form:
            return redirect(url_for('payment'), 307)  # 307 preserves POST data
        
        search_params = {
            'from_city': request.form['from_city'],
            'to_city': request.form['to_city'],
            'travel_date': request.form['travel_date']
        }
        flights = SAMPLE_DATA['flights']
        return render_template('book_flight.html', flights=flights, search_params=search_params)
    
    # Set default dates for initial load
    default_date = datetime.now().strftime('%Y-%m-%d')
    return_date = (datetime.now() + timedelta(days=7)).strftime('%Y-%m-%d')
    return render_template('book_flight.html', 
                         default_date=default_date, 
                         return_date=return_date)

@app.route('/book-bus', methods=['GET', 'POST'])
def book_bus():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    if request.method == 'POST':
        if 'confirm_booking' in request.form:
            return redirect(url_for('payment'), 307)
        
        search_params = {
            'from_city': request.form['from_city'],
            'to_city': request.form['to_city'],
            'travel_date': request.form['travel_date']
        }
        buses = SAMPLE_DATA['buses']
        return render_template('book_bus.html', buses=buses, search_params=search_params)
    
    default_date = datetime.now().strftime('%Y-%m-%d')
    return render_template('book_bus.html', default_date=default_date)

@app.route('/book-train', methods=['GET', 'POST'])
def book_train():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    if request.method == 'POST':
        if 'confirm_booking' in request.form:
            return redirect(url_for('payment'), 307)
        
        search_params = {
            'from_city': request.form['from_city'],
            'to_city': request.form['to_city'],
            'travel_date': request.form['travel_date']
        }
        trains = SAMPLE_DATA['trains']
        return render_template('book_train.html', trains=trains, search_params=search_params)
    
    default_date = datetime.now().strftime('%Y-%m-%d')
    return render_template('book_train.html', default_date=default_date)

@app.route('/book-cab', methods=['GET', 'POST'])
def book_cab():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    if request.method == 'POST':
        if 'confirm_booking' in request.form:
            return redirect(url_for('payment'), 307)
        
        search_params = {
            'from_location': request.form['from_location'],
            'to_location': request.form['to_location']
        }
        cabs = SAMPLE_DATA['cabs']
        return render_template('book_cab.html', cabs=cabs, search_params=search_params)
    
    return render_template('book_cab.html')

@app.route('/book-hotel', methods=['GET', 'POST'])
def book_hotel():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    search_params = None
    hotels = None
    
    if request.method == 'POST':
        if 'confirm_booking' in request.form:
            return redirect(url_for('payment'), 307)
        
        search_params = {
            'location': request.form['location'],
            'check_in': request.form['check_in'],
            'check_out': request.form['check_out'],
            'guests': request.form['guests']
        }
        hotels = SAMPLE_DATA['hotels']
    
    # Set default dates
    default_checkin = datetime.now().strftime('%Y-%m-%d')
    default_checkout = (datetime.now() + timedelta(days=2)).strftime('%Y-%m-%d')
    
    return render_template('book_hotel.html', 
                         hotels=hotels, 
                         search_params=search_params,
                         default_checkin=default_checkin,
                         default_checkout=default_checkout)

@app.route('/book-transport')
def book_transport():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    return render_template('book_transport.html')

# AI Features
@app.route('/ai-planner', methods=['GET', 'POST'])
def ai_planner():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    plan = None
    if request.method == 'POST':
        prompt = request.form.get('prompt', '').strip()
        
        if len(prompt) < 10:
            flash("Please provide at least 10 characters about your trip", 'warning')
            return render_template('ai_planner.html')
        
        try:
            model = genai.GenerativeModel('gemini-1.5-flash')
            response = model.generate_content(
                f"Create a detailed travel itinerary for: {prompt}\n"
                "Include:\n- Daily schedule\n- Activities\n- Transportation\n- Cost estimates",
                generation_config={
                    "temperature": 0.7,
                    "max_output_tokens": 2000,
                }
            )
            plan = response.text
        except Exception as e:
            app.logger.error(f"Gemini API Error: {str(e)}")
            flash("Our travel planner is currently unavailable. Please try again later.", 'danger')
    
    return render_template('ai_planner.html', plan=plan)

@app.route('/multilingual', methods=['GET', 'POST'])
def multilingual():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    
    answer = None
    if request.method == 'POST':
        question = request.form.get('question', '').strip()
        
        if len(question) < 5:
            flash("Please enter a question (at least 5 characters)", 'warning')
            return render_template('multilingual.html')
        
        try:
            model = genai.GenerativeModel('gemini-1.5-flash')
            response = model.generate_content(
                f"Act as a multilingual assistant. Respond to this in the same language as the question: {question}\n"
                "Provide clear, accurate information. If the question is ambiguous, ask for clarification.",
                generation_config={
                    "temperature": 0.3,
                    "max_output_tokens": 1000,
                }
            )
            answer = response.text
        except Exception as e:
            app.logger.error(f"Multilingual API Error: {str(e)}")
            flash("Translation service is currently unavailable. Please try again later.", 'danger')
    
    return render_template('multilingual.html', answer=answer)

if __name__ == '__main__':
    app.run(debug=True)
    #Quels sont les lieux historiques à Paris ?