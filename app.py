import os
import secrets
import time
import requests
from flask import Flask, render_template, request, jsonify, url_for
from flask_sqlalchemy import SQLAlchemy
from werkzeug.utils import secure_filename
from threading import Thread
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders
import datetime
from PIL import Image
import io

# --- Flask App Configuration ---
app = Flask(__name__)
app.config['UPLOAD_FOLDER'] = 'uploads'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///emails.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db = SQLAlchemy(app)

# Email server credentials (UPDATE THESE WITH YOURS)
SMTP_SERVER = 'smtp.gmail.com'
SMTP_PORT = 587
SENDER_EMAIL = 'isharamaiah4@gmail.com'
SENDER_PASSWORD = 'uqho ercw fint dmut' # Use a Gmail App Password

# --- Database Model ---
class Email(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    sender = db.Column(db.String(100), nullable=False)
    recipient = db.Column(db.String(100), nullable=False)
    subject = db.Column(db.String(255), nullable=False)
    sent_at = db.Column(db.DateTime, default=datetime.datetime.now)
    opened = db.Column(db.Boolean, default=False)
    opened_at = db.Column(db.DateTime)
    city = db.Column(db.String(100))
    country = db.Column(db.String(100))
    tracking_id = db.Column(db.String(100), unique=True)
    resend_count = db.Column(db.Integer, default=0)  # New column to prevent endless resends
    
    def __repr__(self):
        return f'<Email {self.recipient}>'

# Create database tables
with app.app_context():
    db.create_all()

# --- Email Sending and Tracking Logic ---
def send_email_with_tracking(sender, recipient, subject, body, tracking_id, attachments=[]):
    """Sends an email with a tracking pixel and attachments."""
    try:
        msg = MIMEMultipart()
        msg['From'] = SENDER_EMAIL
        msg['To'] = recipient
        msg['Subject'] = subject

        # Create the tracking pixel URL
        tracking_url = url_for('track_open', tracking_id=tracking_id, _external=True)
        html_body = f"{body}<img src='{tracking_url}' width='1' height='1' />"
        msg.attach(MIMEText(html_body, 'html'))

        # Attach files
        for filepath in attachments:
            if not os.path.exists(filepath):
                continue
            with open(filepath, "rb") as attachment:
                part = MIMEBase("application", "octet-stream")
                part.set_payload(attachment.read())
            encoders.encode_base64(part)
            filename = os.path.basename(filepath)
            part.add_header("Content-Disposition", f"attachment; filename= {filename}")
            msg.attach(part)
        
        # Connect to SMTP server and send email
        with smtplib.SMTP(SMTP_SERVER, SMTP_PORT) as server:
            server.starttls()
            server.login(SENDER_EMAIL, SENDER_PASSWORD)
            server.sendmail(SENDER_EMAIL, recipient, msg.as_string())
        
        return True
    except Exception as e:
        print(f"Error sending email: {e}")
        return False

def check_and_resend_unopened():
    """A background thread to check and resend unopened emails."""
    while True:
        with app.app_context():
            # Find emails sent more than 2 hours ago that haven't been opened
            two_hours_ago = datetime.datetime.now() - datetime.timedelta(hours=2)
            # Find emails that are not opened, were sent more than 2 hours ago, and have been resent less than 1 time
            # This prevents infinite resends. You can change `resend_count` as needed.
            unopened_emails = Email.query.filter(
                Email.opened == False,
                Email.sent_at < two_hours_ago,
                Email.resend_count == 0  # Only resend once
            ).all()
            
            for email_to_resend in unopened_emails:
                print(f"Resending email to {email_to_resend.recipient}...")
                
                # Update sent time to prevent immediate resend
                email_to_resend.sent_at = datetime.datetime.now()
                
                # Increment the resend counter
                email_to_resend.resend_count += 1

                # Use the original subject and body to resend.
                # Note: The original body is not stored in your DB. You'll need to store it
                # to send the original message again. For now, a placeholder is used.
                resend_body = "Re-sending this email as it was not opened. Please check your inbox."
                
                send_email_with_tracking(
                    email_to_resend.sender,
                    email_to_resend.recipient,
                    email_to_resend.subject,
                    resend_body,
                    email_to_resend.tracking_id
                )
                
                db.session.commit()

        # Check every 10 minutes instead of every hour for quicker testing
        time.sleep(600)  # Check every 10 minutes

# Start the background thread for auto-resend
resend_thread = Thread(target=check_and_resend_unopened)
resend_thread.daemon = True
resend_thread.start()

# --- Routes ---
@app.route('/')
def index():
    return render_template('index.html')

@app.route('/send-email', methods=['POST'])
def send_email():
    sender = request.form.get('sender')
    recipient = request.form.get('recipient')
    subject = request.form.get('subject')
    body = request.form.get('body')
    
    # Generate a unique tracking ID
    tracking_id = secrets.token_urlsafe(16)

    # Handle attachments
    uploaded_files = request.files.getlist('attachments')
    attachment_paths = []
    if not os.path.exists(app.config['UPLOAD_FOLDER']):
        os.makedirs(app.config['UPLOAD_FOLDER'])
    
    for file in uploaded_files:
        if file.filename:
            filename = secure_filename(file.filename)
            filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
            file.save(filepath)
            attachment_paths.append(filepath)

    # Save email info to the database before sending
    new_email = Email(
        sender=sender,
        recipient=recipient,
        subject=subject,
        tracking_id=tracking_id
    )
    db.session.add(new_email)
    
    # Send the email with the tracking pixel
    success = send_email_with_tracking(sender, recipient, subject, body, tracking_id, attachment_paths)
    
    # Clean up uploaded files and update DB based on send status
    for path in attachment_paths:
        if os.path.exists(path):
            os.remove(path)

    if success:
        db.session.commit()
        return jsonify({'message': 'Email sent successfully!', 'status': 'success'})
    else:
        db.session.rollback() # Revert DB changes if sending failed
        return jsonify({'message': 'Failed to send email. Check credentials and try again.', 'status': 'error'}), 500

@app.route('/track_open/<tracking_id>')
def track_open(tracking_id):
    email = Email.query.filter_by(tracking_id=tracking_id).first()
    
    if email and not email.opened:
        email.opened = True
        email.opened_at = datetime.datetime.now()
        
        # Get location from IP address
        try:
            ip_address = request.headers.get('X-Forwarded-For', request.remote_addr)
            if ip_address:
                # Use a reliable IP geolocation service
                response = requests.get(f'http://ip-api.com/json/{ip_address}')
                data = response.json()
                if data['status'] == 'success':
                    email.city = data.get('city')
                    email.country = data.get('country')
        except Exception as e:
            print(f"IP Geolocation error: {e}")
            
        db.session.commit()
    
    # Return a 1x1 pixel image
    img = Image.new('RGB', (1, 1), color='white')
    file_obj = io.BytesIO()
    img.save(file_obj, 'png')
    file_obj.seek(0)
    return file_obj.getvalue(), 200, {'Content-Type': 'image/png'}

@app.route('/get_all_emails', methods=['GET'])
def get_all_emails():
    # Fetch all emails from the database, ordered by sent time (most recent first)
    emails = Email.query.order_by(Email.sent_at.desc()).all()

    # Format the data for the frontend
    emails_list = []
    for email in emails:
        emails_list.append({
            'recipient': email.recipient,
            'subject': email.subject,
            'sent_at': email.sent_at.strftime('%m/%d/%Y, %I:%M:%S %p'),
            'status': 'Opened' if email.opened else 'PENDING',
            'location': f"{email.city}, {email.country}" if email.city else "N/A"
        })

    return jsonify(emails_list)

if __name__ == '__main__':
    # Make sure to create the uploads folder
    if not os.path.exists('uploads'):
        os.makedirs('uploads')
    app.run(debug=True)