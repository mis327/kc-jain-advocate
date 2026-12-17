from flask import Flask, request, jsonify, send_from_directory, redirect, url_for, send_file
from flask_cors import CORS
import sqlite3
import json
from datetime import datetime
import os
import uuid
import base64
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash
import qrcode
import qrcode.image.svg as qrcode_svg
from io import BytesIO
import re
import hashlib
from PIL import Image, ImageDraw, ImageFont
import mimetypes
import shutil
import logging
from logging.handlers import RotatingFileHandler
import time
import traceback
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

# AI photo checks (OpenCV, runs on this server). The site still works if OpenCV is not installed.
try:
    import ai_photo
    AI_PHOTO = ai_photo.models_available()
except Exception as _e:  # pragma: no cover
    ai_photo = None
    AI_PHOTO = False

# Load settings from a .env file next to app.py (never commit .env; it is in .gitignore)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(BASE_DIR, '.env'))
except ImportError:
    pass

# SECURITY FIX: static_folder was '.', which made Flask serve EVERY file in the project
# folder to anyone — including kc_jain_advocate.db (client appointments, password hashes),
# app.py (SMTP password) and app.log. Only the two HTML pages and /uploads are public now.
app = Flask(__name__, static_folder=None)
CORS(app, resources={r"/api/*": {"origins": os.environ.get('CORS_ORIGINS', '*')}})

# Configuration (absolute paths so the app works no matter which folder it is started from)
DATABASE = os.path.join(BASE_DIR, 'kc_jain_advocate.db')
UPLOAD_FOLDER = os.path.join(BASE_DIR, 'uploads')
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp', 'mp4', 'mov', 'avi', 'pdf', 'doc', 'docx'}
MAX_CONTENT_LENGTH = 100 * 1024 * 1024  # 100MB max file size
MAX_IMAGE_SIZE = 10 * 1024 * 1024  # 10MB max image size
MAX_VIDEO_SIZE = 100 * 1024 * 1024  # 100MB max video size

# Public address printed inside QR codes. Keep this the same as before so QR codes that are
# already printed and stuck on trees keep working.
PUBLIC_BASE_URL = os.environ.get('PUBLIC_BASE_URL', 'https://annainframis.pythonanywhere.com').rstrip('/')

# SECURITY FIX: the Gmail password used to be written here in plain text. It now comes from
# .env. Gmail only accepts a 16-character "App Password" (Google Account > Security >
# 2-Step Verification > App passwords) — a normal password gives the 534/535 errors in app.log.
SMTP_SERVER = os.environ.get('SMTP_SERVER', 'smtp.gmail.com')
SMTP_PORT = int(os.environ.get('SMTP_PORT', '587'))
SMTP_USERNAME = os.environ.get('SMTP_USERNAME', '')
SMTP_PASSWORD = os.environ.get('SMTP_PASSWORD', '')
ADMIN_EMAIL = os.environ.get('ADMIN_EMAIL', 'kcjain@gmail.com')
EMAIL_ENABLED = bool(SMTP_USERNAME and SMTP_PASSWORD)


def to_url_path(*parts):
    """Join path parts with '/' for URLs. os.path.join uses '\\' on Windows, which produced
    broken URLs like /uploads/images\\abc.jpg (the cause of the 'File not found:
    imageseac709...' errors in app.log)."""
    return '/'.join(str(p).replace('\\', '/').strip('/') for p in parts if p)

app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
app.config['MAX_CONTENT_LENGTH'] = MAX_CONTENT_LENGTH
app.config['MAX_IMAGE_SIZE'] = MAX_IMAGE_SIZE
app.config['MAX_VIDEO_SIZE'] = MAX_VIDEO_SIZE
app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 0  # Disable caching for development
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'dev-secret-key-change-in-production')
app.config['SESSION_TYPE'] = 'filesystem'
app.config['PERMANENT_SESSION_LIFETIME'] = 86400  # 24 hours

# Create upload folders if not exists
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
os.makedirs(os.path.join(UPLOAD_FOLDER, 'images'), exist_ok=True)
os.makedirs(os.path.join(UPLOAD_FOLDER, 'videos'), exist_ok=True)
os.makedirs(os.path.join(UPLOAD_FOLDER, 'qrcodes'), exist_ok=True)
os.makedirs(os.path.join(UPLOAD_FOLDER, 'documents'), exist_ok=True)
os.makedirs(os.path.join(UPLOAD_FOLDER, 'thumbnails'), exist_ok=True)
os.makedirs(os.path.join(UPLOAD_FOLDER, 'profile'), exist_ok=True)
os.makedirs(os.path.join(UPLOAD_FOLDER, 'temp'), exist_ok=True)
os.makedirs(os.path.join(UPLOAD_FOLDER, 'newspapers'), exist_ok=True)  # Added for newspapers
os.makedirs(os.path.join(UPLOAD_FOLDER, 'others'), exist_ok=True)

# Setup logging
log_handler = RotatingFileHandler(os.path.join(BASE_DIR, 'app.log'), maxBytes=10485760, backupCount=10)
log_handler.setFormatter(logging.Formatter(
    '%(asctime)s %(levelname)s: %(message)s [in %(pathname)s:%(lineno)d]'
))
log_handler.setLevel(logging.INFO)
app.logger.addHandler(log_handler)
app.logger.setLevel(logging.INFO)
app.logger.info('KC Jain Advocate Website startup')

# ==================== DATABASE INITIALIZATION ====================
def init_db():
    """Initialize SQLite database with all required tables"""
    try:
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        
        # Content table with improved schema
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS content (
                id TEXT PRIMARY KEY,
                type TEXT NOT NULL,
                title TEXT NOT NULL,
                text TEXT,
                category TEXT,
                image_urls TEXT,  -- Store multiple image URLs as JSON
                video_url TEXT,
                created_date TIMESTAMP,
                updated_date TIMESTAMP,
                status TEXT DEFAULT 'Active',
                media_type TEXT,
                file_count INTEGER DEFAULT 0,
                style TEXT DEFAULT 'default',
                priority INTEGER DEFAULT 0,
                tags TEXT,
                views INTEGER DEFAULT 0,
                likes INTEGER DEFAULT 0,
                shares INTEGER DEFAULT 0,
                author TEXT DEFAULT 'KC Jain',
                featured BOOLEAN DEFAULT 0,
                language TEXT DEFAULT 'en',
                seo_title TEXT,
                seo_description TEXT,
                seo_keywords TEXT
            )
        ''')
        
        # QR Data table with improved schema
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS qr_data (
                id TEXT PRIMARY KEY,
                tree_id TEXT NOT NULL,
                tree_name TEXT NOT NULL,
                scientific_name TEXT,
                planted_date TEXT,
                location TEXT,
                coordinates TEXT,
                planted_by TEXT,
                maintenance_by TEXT,
                tree_age TEXT,
                tree_height TEXT,
                description TEXT,
                health_status TEXT DEFAULT 'Good',
                last_maintenance TEXT,
                next_maintenance TEXT,
                watering_schedule TEXT,
                qr_code_url TEXT,
                tree_image_urls TEXT,  -- Store multiple image URLs as JSON
                tree_video_url TEXT,
                created_date TIMESTAMP,
                updated_date TIMESTAMP,
                status TEXT DEFAULT 'Active',
                qr_style TEXT DEFAULT 'default',
                qr_scan_count INTEGER DEFAULT 0,
                qr_download_count INTEGER DEFAULT 0,
                qr_print_count INTEGER DEFAULT 0,
                tree_age_years INTEGER,
                tree_age_months INTEGER,
                girth_size TEXT,
                canopy_size TEXT,
                soil_type TEXT,
                watering_frequency TEXT,
                fertilizer_schedule TEXT,
                pest_control TEXT,
                special_notes TEXT
            )
        ''')
        
        # Newspapers table - ADDED
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS newspapers (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                date TEXT NOT NULL,
                title TEXT,
                caption TEXT,
                image_url TEXT,
                created_date TIMESTAMP,
                updated_date TIMESTAMP,
                status TEXT DEFAULT 'Active',
                views INTEGER DEFAULT 0
            )
        ''')
        
        # Books table - ADDED
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS books (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                url TEXT NOT NULL,
                author TEXT,
                description TEXT,
                category TEXT,
                created_date TIMESTAMP,
                updated_date TIMESTAMP,
                status TEXT DEFAULT 'Active',
                views INTEGER DEFAULT 0
            )
        ''')
        
        # Appointments table - ADDED
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS appointments (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT NOT NULL,
                phone TEXT NOT NULL,
                date TEXT NOT NULL,
                time TEXT,
                type TEXT,
                matter TEXT NOT NULL,
                created_date TIMESTAMP,
                status TEXT DEFAULT 'Pending',
                notes TEXT
            )
        ''')
        
        # Requests table - ADDED
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS requests (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT NOT NULL,
                phone TEXT,
                subject TEXT NOT NULL,
                message TEXT NOT NULL,
                created_date TIMESTAMP,
                status TEXT DEFAULT 'Pending',
                response TEXT
            )
        ''')
        
        # Profile config table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS profile_config (
                key TEXT PRIMARY KEY,
                value TEXT,
                thumbnail TEXT,
                updated_at TIMESTAMP,
                metadata TEXT,
                version INTEGER DEFAULT 1,
                created_at TIMESTAMP
            )
        ''')
        
        # Admin users table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS admin_users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                name TEXT,
                role TEXT DEFAULT 'admin',
                created_date TIMESTAMP,
                last_login TIMESTAMP,
                last_ip TEXT,
                login_count INTEGER DEFAULT 0,
                status TEXT DEFAULT 'Active',
                profile_picture TEXT,
                permissions TEXT,
                two_factor_enabled BOOLEAN DEFAULT 0,
                two_factor_secret TEXT
            )
        ''')
        
        # Settings table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT,
                updated_at TIMESTAMP,
                description TEXT,
                type TEXT DEFAULT 'string',
                group_name TEXT DEFAULT 'general'
            )
        ''')
        
        # Sessions table for managing user sessions
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                user_id INTEGER,
                token TEXT,
                ip_address TEXT,
                user_agent TEXT,
                created_at TIMESTAMP,
                expires_at TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES admin_users (id)
            )
        ''')
        
        # Approved reference photos of KC Jain, stored as face fingerprints (128 numbers each)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS face_refs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                embedding TEXT NOT NULL,
                source TEXT,
                created_at TIMESTAMP
            )
        ''')

        # Activity log table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS activity_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                action TEXT,
                entity_type TEXT,
                entity_id TEXT,
                details TEXT,
                ip_address TEXT,
                user_agent TEXT,
                created_at TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES admin_users (id)
            )
        ''')
        
        conn.commit()
        
        # Check and add missing columns to existing tables
        try:
            # Check if created_at exists in settings table
            cursor.execute("PRAGMA table_info(settings)")
            columns = [column[1] for column in cursor.fetchall()]
            
            # Add missing columns if needed
            if 'created_at' not in columns:
                cursor.execute("ALTER TABLE settings ADD COLUMN created_at TIMESTAMP")
                app.logger.info("Added created_at column to settings table")
            
            # Add group_name if missing
            if 'group_name' not in columns:
                cursor.execute("ALTER TABLE settings ADD COLUMN group_name TEXT DEFAULT 'general'")
                app.logger.info("Added group_name column to settings table")
            
            # Add type if missing
            if 'type' not in columns:
                cursor.execute("ALTER TABLE settings ADD COLUMN type TEXT DEFAULT 'string'")
                app.logger.info("Added type column to settings table")
            
            # Add description if missing
            if 'description' not in columns:
                cursor.execute("ALTER TABLE settings ADD COLUMN description TEXT")
                app.logger.info("Added description column to settings table")
                
        except Exception as e:
            app.logger.warning(f"Error altering settings table: {e}")
        
        conn.commit()
        
        # Tree page template fields (added Dec 2026). Existing rows keep NULL and the page falls back
        # to what the description itself states, so nothing is invented.
        try:
            cursor.execute("PRAGMA table_info(qr_data)")
            qr_cols = [c[1] for c in cursor.fetchall()]
            for col in ('common_name', 'local_name', 'family', 'references_text'):
                if col not in qr_cols:
                    cursor.execute(f"ALTER TABLE qr_data ADD COLUMN {col} TEXT")
                    app.logger.info(f"Added {col} column to qr_data")
            conn.commit()
        except Exception as e:
            app.logger.warning(f"Error altering qr_data table: {e}")

        # Insert default admin user if not exists (password: admin123)
        cursor.execute("SELECT * FROM admin_users WHERE email = 'kcjain@gmail.com'")
        if not cursor.fetchone():
            password_hash = generate_password_hash(os.environ.get('ADMIN_DEFAULT_PASSWORD', 'admin123'))
            cursor.execute('''
                INSERT INTO admin_users (email, password_hash, name, role, created_date, status, permissions)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            ''', (
                'kcjain@gmail.com', 
                password_hash, 
                'KC Jain', 
                'super_admin', 
                datetime.now().isoformat(), 
                'Active',
                json.dumps(['all'])
            ))
            app.logger.info("Default admin user created")
        
        cursor.execute("SELECT * FROM admin_users WHERE email = 'shivamsharmaanna@gmail.com'")
        if not cursor.fetchone():
            password_hash = generate_password_hash(os.environ.get('ADMIN_DEFAULT_PASSWORD', 'admin123'))
            cursor.execute('''
                INSERT INTO admin_users (email, password_hash, name, role, created_date, status, permissions)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            ''', (
                'shivamsharmaanna@gmail.com', 
                password_hash, 
                'Shivam Sharma', 
                'admin', 
                datetime.now().isoformat(), 
                'Active',
                json.dumps(['content', 'qr', 'profile'])
            ))
            app.logger.info("Second admin user created")
        
        # Check if default profile image exists
        cursor.execute("SELECT * FROM profile_config WHERE key = 'profile-image'")
        if not cursor.fetchone():
            # Create a default profile image placeholder
            default_profile_path = os.path.join(UPLOAD_FOLDER, 'profile', 'default-profile.jpg')
            os.makedirs(os.path.dirname(default_profile_path), exist_ok=True)
            
            # Create a simple default profile image if it doesn't exist
            if not os.path.exists(default_profile_path):
                try:
                    # Create a simple colored placeholder image
                    img = Image.new('RGB', (400, 400), color='#0a1929')
                    draw = ImageDraw.Draw(img)
                    
                    # Try to use a font, fallback to default if not available
                    try:
                        font = ImageFont.truetype("arial.ttf", 48)
                    except:
                        font = ImageFont.load_default()
                    
                    # Draw text
                    draw.text((200, 150), "KC", fill='#c9a959', anchor='mm', font=font)
                    draw.text((200, 220), "JAIN", fill='#c9a959', anchor='mm', font=font)
                    draw.text((200, 300), "Supreme Court", fill='#ffffff', anchor='mm', font=ImageFont.load_default())
                    
                    img.save(default_profile_path, quality=95)
                    app.logger.info("Default profile image created successfully")
                except Exception as e:
                    app.logger.error(f"Error creating default profile image: {e}")
            
            cursor.execute('''
                INSERT INTO profile_config (key, value, thumbnail, updated_at, metadata, created_at, version)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            ''', (
                'profile-image',
                '/uploads/profile/default-profile.jpg',
                '/uploads/profile/default-profile.jpg',
                datetime.now().isoformat(),
                json.dumps({'name': 'Default Profile', 'type': 'default', 'created': True}),
                datetime.now().isoformat(),
                1
            ))
        
        # Insert default settings
        default_settings = [
            ('site_title', 'KC Jain - Supreme Court Advocate', 'Website title', 'string', 'general'),
            ('site_description', 'Distinguished Supreme Court practice with a legacy of landmark judgments', 'Website description', 'string', 'general'),
            ('contact_email', 'kcjain@gmail.com', 'Primary contact email', 'string', 'contact'),
            ('contact_phone', '+91 94122 63072', 'Contact phone number', 'string', 'contact'),
            ('address', 'Room No. 7, Supreme Court Complex, New Delhi - 110001', 'Office address', 'text', 'contact'),
            ('working_hours', 'Mon - Sat: 10:00 AM - 6:00 PM', 'Working hours', 'string', 'general'),
            ('enable_qr_system', 'true', 'Enable QR code system', 'boolean', 'features'),
            ('enable_comments', 'false', 'Enable comments on content', 'boolean', 'features'),
            ('maintenance_mode', 'false', 'Maintenance mode status', 'boolean', 'system'),
            ('analytics_id', '', 'Google Analytics ID', 'string', 'analytics'),
            ('facebook_url', '#', 'Facebook page URL', 'string', 'social'),
            ('twitter_url', '#', 'Twitter profile URL', 'string', 'social'),
            ('linkedin_url', '#', 'LinkedIn profile URL', 'string', 'social'),
            ('instagram_url', '#', 'Instagram profile URL', 'string', 'social')
        ]
        
        now = datetime.now().isoformat()
        for key, value, description, type_val, group in default_settings:
            cursor.execute("SELECT * FROM settings WHERE key = ?", (key,))
            if not cursor.fetchone():
                cursor.execute('''
                    INSERT INTO settings (key, value, updated_at, description, type, group_name)
                    VALUES (?, ?, ?, ?, ?, ?)
                ''', (key, value, now, description, type_val, group))
        
        conn.commit()
        repair_windows_paths(conn)
        apply_photo_labels(conn)
        conn.close()
        app.logger.info("Database initialized successfully")
        
    except Exception as e:
        app.logger.error(f"Database initialization error: {e}")
        app.logger.error(traceback.format_exc())

def _fix_path_text(value):
    """Turn '/uploads/images\\abc.jpg' (and the JSON-escaped form) into '/uploads/images/abc.jpg'."""
    if not value or '\\' not in value:
        return value
    return value.replace('\\\\', '/').replace('\\', '/')


def repair_windows_paths(conn):
    """One-time repair: rows saved while the site ran on Windows contain backslashes in their
    file URLs. On Linux (PythonAnywhere) those files can't be found and click-to-zoom breaks."""
    targets = {
        'content': ['image_urls', 'video_url'],
        'newspapers': ['image_url'],
        'qr_data': ['tree_image_urls', 'tree_video_url', 'qr_code_url'],
        'profile_config': ['value', 'thumbnail'],
    }
    fixed = 0
    cursor = conn.cursor()
    for table, columns in targets.items():
        key = 'key' if table == 'profile_config' else 'id'
        for column in columns:
            rows = cursor.execute(f"SELECT {key}, {column} FROM {table} WHERE {column} LIKE '%\\%'").fetchall()
            for row_id, value in rows:
                cursor.execute(f"UPDATE {table} SET {column} = ? WHERE {key} = ?", (_fix_path_text(value), row_id))
                fixed += 1
    conn.commit()
    if fixed:
        app.logger.info(f"Repaired {fixed} file path(s) that contained Windows backslashes")


def apply_photo_labels(conn):
    """One-time, non-destructive: add a 'category' (tree / flower / leaf / fruit / bark / other) to
    existing tree photos from photo_labels.json, so each photo appears in the matching section of
    the tree page. Photos that already have a category are never changed."""
    path = os.path.join(BASE_DIR, 'photo_labels.json')
    if not os.path.exists(path):
        return
    try:
        spec = json.load(open(path, encoding='utf-8'))
        version = spec.get('version', '1')
        cur = conn.cursor()
        done = cur.execute("SELECT value FROM settings WHERE key = 'photo_labels_applied'").fetchone()
        if done and done[0] == version:
            return
        labels = spec.get('labels', {})
        changed = 0
        for row_id, raw in cur.execute("SELECT id, tree_image_urls FROM qr_data WHERE tree_image_urls IS NOT NULL AND tree_image_urls != ''").fetchall():
            try:
                imgs = json.loads(raw)
            except Exception:
                continue
            touched = False
            for im in imgs if isinstance(imgs, list) else []:
                if isinstance(im, dict) and not im.get('category') and labels.get(im.get('url')):
                    im['category'] = labels[im['url']]
                    touched = True
            if touched:
                cur.execute("UPDATE qr_data SET tree_image_urls = ? WHERE id = ?", (json.dumps(imgs, ensure_ascii=False), row_id))
                changed += 1
        now = datetime.now().isoformat()
        if done:
            cur.execute("UPDATE settings SET value = ?, updated_at = ? WHERE key = 'photo_labels_applied'", (version, now))
        else:
            cur.execute("INSERT INTO settings (key, value, updated_at, description, type, group_name) VALUES ('photo_labels_applied', ?, ?, 'Photo category labels applied', 'string', 'system')", (version, now))
        conn.commit()
        app.logger.info(f"Photo categories added to {changed} tree(s)")
    except Exception as e:
        app.logger.error(f"Photo label migration failed: {e}")


PHOTO_CATEGORIES = {'tree', 'flower', 'leaf', 'fruit', 'bark', 'other'}

def _photo_meta(src):
    """Category, caption and photo credit sent by the admin form for one photo."""
    meta = {}
    if not isinstance(src, dict):
        return meta
    if src.get('category') in PHOTO_CATEGORIES:
        meta['category'] = src['category']
    for key in ('caption', 'credit'):
        if isinstance(src.get(key), str):
            meta[key] = src[key].strip()[:300]
    return meta

def _save_tree_files(files):
    """Save uploaded tree photos/video. Returns (images aligned with files, video_url, failed names)."""
    saved_images, video_url, failed = [], None, []
    for file_data in files:
        filename = file_data.get('name', f"tree_{uuid.uuid4().hex}")
        saved = save_base64_file(file_data.get('data', ''), filename)
        if not saved:
            failed.append(filename)
            saved_images.append(None)
            continue
        if saved.get('type') == 'image':
            img = {'url': saved['url'], 'thumbnail': saved.get('thumbnail', saved['url']),
                   'size': saved.get('size', 0), 'dimensions': saved.get('dimensions', None)}
            img.update(_photo_meta(file_data))
            saved_images.append(img)
        else:
            saved_images.append(None)
            if saved.get('type') == 'video':
                video_url = saved['url']
    return saved_images, video_url, failed

def _order_tree_images(spec, existing_images, saved_images):
    """Build the final photo list from the form's 'images' list: each entry is {url} for a photo
    that is already saved or {file: n} for the n-th uploaded file, plus category/caption/credit."""
    by_url = {im.get('url'): dict(im) for im in existing_images if isinstance(im, dict)}
    out = []
    for entry in spec:
        if not isinstance(entry, dict):
            continue
        if entry.get('url') in by_url:
            im = by_url[entry['url']]
        elif isinstance(entry.get('file'), int) and 0 <= entry['file'] < len(saved_images) and saved_images[entry['file']]:
            im = saved_images[entry['file']]
        else:
            continue
        im.update(_photo_meta(entry))
        out.append(im)
    return out

def _tree_id_taken(cursor, tree_id, own_id=None):
    if not tree_id:
        return None
    row = cursor.execute("SELECT id FROM qr_data WHERE tree_id = ? AND status = 'Active' AND id != ?", (tree_id, own_id or '')).fetchone()
    return row[0] if row else None


def _make_placeholder(path, size, lines):
    """Create a simple branded placeholder image if it is missing."""
    if os.path.exists(path):
        return
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        img = Image.new('RGB', size, color='#0a1929')
        draw = ImageDraw.Draw(img)
        try:
            font = ImageFont.truetype("arial.ttf", 40)
        except Exception:
            font = ImageFont.load_default()
        step = size[1] // (len(lines) + 1)
        for i, (text, colour) in enumerate(lines, start=1):
            draw.text((size[0] // 2, step * i), text, fill=colour, anchor='mm', font=font)
        img.save(path, quality=90)
        app.logger.info(f"Created placeholder image: {path}")
    except Exception as e:
        app.logger.error(f"Could not create placeholder {path}: {e}")


def ensure_placeholder_images():
    """The pages fall back to these two files. When they were missing, every broken image
    retried forever (the ~350 'default-profile.jpg' errors per page load in app.log)."""
    _make_placeholder(os.path.join(UPLOAD_FOLDER, 'profile', 'default-profile.jpg'), (400, 400),
                      [("KC JAIN", '#c9a959'), ("Supreme Court", '#ffffff')])
    _make_placeholder(os.path.join(UPLOAD_FOLDER, 'newspapers', 'default-newspaper.jpg'), (600, 400),
                      [("Newspaper", '#c9a959'), ("image unavailable", '#ffffff')])


# Initialize database on startup
init_db()
ensure_placeholder_images()

# ==================== HELPER FUNCTIONS ====================
def allowed_file(filename):
    """Check if file extension is allowed"""
    if '.' not in filename:
        return False
    ext = filename.rsplit('.', 1)[1].lower()
    return ext in ALLOWED_EXTENSIONS

def get_file_type(filename):
    """Determine file type based on extension"""
    ext = filename.rsplit('.', 1)[1].lower() if '.' in filename else ''
    
    if ext in ['jpg', 'jpeg', 'png', 'gif', 'webp', 'bmp', 'svg']:
        return 'image'
    elif ext in ['mp4', 'mov', 'avi', 'mkv', 'webm', 'flv', 'wmv']:
        return 'video'
    elif ext in ['pdf']:
        return 'pdf'
    elif ext in ['doc', 'docx', 'txt', 'rtf', 'odt']:
        return 'document'
    elif ext in ['mp3', 'wav', 'ogg', 'flac']:
        return 'audio'
    else:
        return 'other'

def create_thumbnail(image_path, thumbnail_path, size=(300, 300)):
    """Create thumbnail for image"""
    try:
        if os.path.exists(image_path):
            img = Image.open(image_path)
            
            # Convert to RGB if necessary
            if img.mode in ('RGBA', 'LA', 'P'):
                rgb_img = Image.new('RGB', img.size, (255, 255, 255))
                rgb_img.paste(img, mask=img.split()[-1] if img.mode == 'RGBA' else None)
                img = rgb_img
            
            img.thumbnail(size, Image.Resampling.LANCZOS)
            
            # Create directory if it doesn't exist
            os.makedirs(os.path.dirname(thumbnail_path), exist_ok=True)
            
            img.save(thumbnail_path, optimize=True, quality=85)
            app.logger.info(f"Thumbnail created: {thumbnail_path}")
            return True
    except Exception as e:
        app.logger.error(f"Error creating thumbnail: {e}")
    return False

def save_base64_file(base64_data, filename, subfolder=''):
    """Save base64 encoded file to disk and return URL"""
    temp_path = None
    try:
        # Extract base64 content
        if ',' in base64_data:
            base64_data = base64_data.split(',')[1]
        
        # Decode and save
        file_data = base64.b64decode(base64_data)
        
        # Check file size
        file_size = len(file_data)
        file_type = get_file_type(filename)
        
        if file_type == 'image' and file_size > app.config['MAX_IMAGE_SIZE']:
            raise Exception(f"Image size exceeds {app.config['MAX_IMAGE_SIZE'] // (1024*1024)}MB limit")
        elif file_type == 'video' and file_size > app.config['MAX_VIDEO_SIZE']:
            raise Exception(f"Video size exceeds {app.config['MAX_VIDEO_SIZE'] // (1024*1024)}MB limit")
        
        # Create unique filename
        ext = filename.rsplit('.', 1)[1].lower() if '.' in filename else 'bin'
        unique_name = f"{uuid.uuid4().hex}.{ext}"
        
        # Determine subfolder based on file type and purpose
        if 'profile' in filename.lower() or subfolder == 'profile':
            save_path = os.path.join('profile', unique_name)
        elif 'newspaper' in filename.lower() or subfolder == 'newspapers':
            save_path = os.path.join('newspapers', unique_name)
        elif subfolder == 'site':
            save_path = os.path.join('site', unique_name)
        elif file_type == 'image':
            save_path = os.path.join('images', unique_name)
        elif file_type == 'video':
            save_path = os.path.join('videos', unique_name)
        elif ext == 'png' and 'qr' in filename.lower():
            save_path = os.path.join('qrcodes', unique_name)
        elif file_type == 'pdf':
            save_path = os.path.join('documents', unique_name)
        else:
            save_path = os.path.join('others', unique_name)
        
        # Save file
        full_path = os.path.join(app.config['UPLOAD_FOLDER'], save_path)
        os.makedirs(os.path.dirname(full_path), exist_ok=True)
        
        # Save to temp first to verify
        temp_path = full_path + '.tmp'
        with open(temp_path, 'wb') as f:
            f.write(file_data)
        
        # Verify file integrity (for images)
        if file_type == 'image':
            try:
                img = Image.open(temp_path)
                img.verify()
                # Reopen after verify (verify closes the file)
                img = Image.open(temp_path)
                
                # Optimize image
                if img.mode in ('RGBA', 'LA'):
                    background = Image.new('RGB', img.size, (255, 255, 255))
                    background.paste(img, mask=img.split()[-1] if img.mode == 'RGBA' else None)
                    img = background
                
                # Resize if too large (max 1920px on longest side)
                max_size = 1920
                if max(img.size) > max_size:
                    img.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
                
                # Save optimized image
                img.save(full_path, optimize=True, quality=90)
                
                # Create thumbnail
                thumbnail_path = os.path.join('thumbnails', f"thumb_{unique_name}")
                full_thumbnail_path = os.path.join(app.config['UPLOAD_FOLDER'], thumbnail_path)
                create_thumbnail(full_path, full_thumbnail_path)
                
                # Remove temp file
                if os.path.exists(temp_path):
                    os.remove(temp_path)
                
                return {
                    'url': '/' + to_url_path('uploads', save_path),
                    'thumbnail': '/' + to_url_path('uploads', thumbnail_path),
                    'type': 'image',
                    'size': os.path.getsize(full_path),
                    'originalSize': file_size,
                    'dimensions': img.size
                }
            except Exception as e:
                app.logger.error(f"Image verification failed: {e}")
                if os.path.exists(temp_path):
                    os.remove(temp_path)
                raise Exception(f"Invalid image file: {e}")
        else:
            # For non-image files, just move from temp
            shutil.move(temp_path, full_path)
            
            return {
                'url': '/' + to_url_path('uploads', save_path),
                'type': file_type,
                'size': file_size
            }
            
    except Exception as e:
        app.logger.error(f"Error saving file: {e}")
        # Clean up temp file if it exists
        if temp_path and os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except:
                pass
        return None

def format_date(date_str):
    """Format date for display"""
    try:
        if not date_str:
            return 'Recent'
        
        # Handle different date formats
        if isinstance(date_str, str):
            # Try to parse ISO format
            try:
                date = datetime.fromisoformat(date_str.replace('Z', '+00:00'))
            except:
                # Try other common formats
                try:
                    date = datetime.strptime(date_str, '%Y-%m-%d')
                except:
                    try:
                        date = datetime.strptime(date_str, '%d/%m/%Y')
                    except:
                        try:
                            date = datetime.strptime(date_str, '%d-%m-%Y')
                        except:
                            return date_str
        else:
            date = date_str
        
        now = datetime.now()
        diff = (now - date).days
        
        if diff < 0:
            return date.strftime('%d %b %Y')
        elif diff == 0:
            return 'Today'
        elif diff == 1:
            return 'Yesterday'
        elif diff < 7:
            return f'{diff} days ago'
        elif diff < 30:
            weeks = diff // 7
            return f'{weeks} week{"s" if weeks > 1 else ""} ago'
        elif diff < 365:
            months = diff // 30
            return f'{months} month{"s" if months > 1 else ""} ago'
        else:
            return date.strftime('%d %b %Y')
    except Exception as e:
        app.logger.error(f"Date formatting error: {e}")
        return 'Recent'

def get_embeddable_url(url):
    """Convert various URL types to embeddable format"""
    if not url or not isinstance(url, str):
        return url
    
    # Already our upload URL
    if url.startswith('/uploads/'):
        return url
    
    # Google Drive
    if 'drive.google.com' in url:
        file_id_match = re.search(r'/d/([a-zA-Z0-9_-]+)', url) or \
                       re.search(r'id=([a-zA-Z0-9_-]+)', url) or \
                       re.search(r'file/d/([a-zA-Z0-9_-]+)', url)
        if file_id_match:
            file_id = file_id_match.group(1)
            return f'https://drive.google.com/file/d/{file_id}/preview'
    
    # YouTube
    if 'youtube.com' in url or 'youtu.be' in url:
        video_id_match = re.search(r'(?:youtube\.com\/watch\?v=|youtu\.be\/|youtube\.com\/embed\/)([a-zA-Z0-9_-]+)', url)
        if video_id_match:
            video_id = video_id_match.group(1)
            return f'https://www.youtube.com/embed/{video_id}'
    
    # Vimeo
    if 'vimeo.com' in url:
        video_id_match = re.search(r'vimeo\.com/(\d+)', url) or \
                        re.search(r'player\.vimeo\.com/video/(\d+)', url)
        if video_id_match:
            video_id = video_id_match.group(1)
            return f'https://player.vimeo.com/video/{video_id}'
    
    # Facebook
    if 'facebook.com' in url:
        return url.replace('watch?v=', 'embed/')
    
    return url

def verify_admin(email, password):
    """Verify admin credentials"""
    try:
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        
        cursor.execute("SELECT password_hash FROM admin_users WHERE email = ? AND status = 'Active'", (email,))
        row = cursor.fetchone()
        user = None
        if row:
            stored = row[0] or ''
            legacy = hashlib.sha256(password.encode()).hexdigest()
            if stored == legacy:
                # Old unsalted SHA-256 hash: accept once, then upgrade to a salted hash
                user = True
                cursor.execute('UPDATE admin_users SET password_hash = ? WHERE email = ?',
                               (generate_password_hash(password), email))
                conn.commit()
            elif stored and not re.fullmatch(r'[0-9a-f]{64}', stored) and check_password_hash(stored, password):
                user = True
        conn.close()
        
        if user:
            # Update last login
            conn = sqlite3.connect(DATABASE)
            cursor = conn.cursor()
            cursor.execute('''
                UPDATE admin_users SET last_login = ?, login_count = login_count + 1 WHERE email = ?
            ''', (datetime.now().isoformat(), email))
            conn.commit()
            conn.close()
            
            app.logger.info(f"Admin login successful: {email}")
            return True
        else:
            app.logger.warning(f"Failed login attempt: {email}")
            return False
    except Exception as e:
        app.logger.error(f"Error verifying admin: {e}")
        return False

def log_activity(user_id, action, entity_type, entity_id, details=None, ip_address=None, user_agent=None):
    """Log admin activity"""
    try:
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT INTO activity_log (user_id, action, entity_type, entity_id, details, ip_address, user_agent, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            user_id,
            action,
            entity_type,
            entity_id,
            json.dumps(details) if details else None,
            ip_address,
            user_agent,
            datetime.now().isoformat()
        ))
        
        conn.commit()
        conn.close()
    except Exception as e:
        app.logger.error(f"Error logging activity: {e}")

def send_consultation_notification(appointment_data):
    """Send email notification for new consultation request"""
    if not EMAIL_ENABLED:
        app.logger.info("Email notifications disabled")
        return False
    
    try:
        # Create message
        msg = MIMEMultipart()
        msg['From'] = SMTP_USERNAME
        msg['To'] = ADMIN_EMAIL
        msg['Subject'] = f"New Consultation Request - {appointment_data.get('name')}"
        
        # Escape visitor-typed text so it can't inject HTML/links into the email
        from html import escape as _esc
        appointment_data = {k: _esc(str(v)) if v is not None else '' for k, v in appointment_data.items()}

        # Email body
        body = f"""
        <html>
        <body style="font-family: Arial, sans-serif; line-height: 1.6;">
            <h2 style="color: #c9a959;">New Consultation Request</h2>
            <div style="background: #f5f5f5; padding: 20px; border-radius: 8px;">
                <p><strong>Name:</strong> {appointment_data.get('name')}</p>
                <p><strong>Email:</strong> {appointment_data.get('email')}</p>
                <p><strong>Phone:</strong> {appointment_data.get('phone')}</p>
                <p><strong>Preferred Date:</strong> {appointment_data.get('date')}</p>
                <p><strong>Preferred Time:</strong> {appointment_data.get('time')}</p>
                <p><strong>Consultation Type:</strong> {appointment_data.get('type')}</p>
                <p><strong>Matter Description:</strong><br>{appointment_data.get('matter')}</p>
                <p><strong>Submitted on:</strong> {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</p>
            </div>
            <p style="margin-top: 20px;">
                <a href="{PUBLIC_BASE_URL}/" style="background: #c9a959; color: #0a1a2f; padding: 10px 20px; text-decoration: none; border-radius: 5px;">
                    View in Admin Panel
                </a>
            </p>
        </body>
        </html>
        """
        
        msg.attach(MIMEText(body, 'html'))
        
        # Send email
        server = smtplib.SMTP(SMTP_SERVER, SMTP_PORT)
        server.starttls()
        server.login(SMTP_USERNAME, SMTP_PASSWORD)
        server.send_message(msg)
        server.quit()
        
        app.logger.info(f"Consultation notification email sent for {appointment_data.get('name')}")
        return True
        
    except Exception as e:
        app.logger.error(f"Failed to send email: {e}")
        return False

def cleanup_temp_files():
    """Clean up old temporary files"""
    try:
        temp_dir = os.path.join(app.config['UPLOAD_FOLDER'], 'temp')
        if os.path.exists(temp_dir):
            now = time.time()
            for filename in os.listdir(temp_dir):
                filepath = os.path.join(temp_dir, filename)
                if os.path.isfile(filepath):
                    # Remove files older than 1 hour
                    if os.path.getmtime(filepath) < now - 3600:
                        os.remove(filepath)
    except Exception as e:
        app.logger.error(f"Error cleaning temp files: {e}")

# Run cleanup on startup
cleanup_temp_files()

# ==================== API ENDPOINTS ====================

@app.route('/')
@app.route('/index.html')
def serve_frontend():
    """Serve the main HTML file"""
    return send_from_directory(BASE_DIR, 'index.html')

@app.route('/tree-viewer.html')
def serve_tree_viewer():
    """Public page opened when a tree QR code is scanned"""
    return send_from_directory(BASE_DIR, 'tree-viewer.html')

@app.route('/favicon.ico')
def favicon():
    """Stops the favicon 404 on every page load"""
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
           '<rect width="64" height="64" rx="14" fill="#0a1a2f"/>'
           '<text x="32" y="42" font-size="26" text-anchor="middle" fill="#c9a959" '
           'font-family="Georgia,serif" font-weight="bold">KC</text></svg>')
    return app.response_class(svg, mimetype='image/svg+xml')

@app.route('/tree/<tree_id>')
def get_tree_data(tree_id):
    """Serve tree data page when QR is scanned - displays all tree details"""
    # You can either:
    # Option 1: Return JSON data directly
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    
    cursor.execute('SELECT * FROM qr_data WHERE id = ? AND status = "Active"', (tree_id,))
    tree = cursor.fetchone()
    conn.close()
    
    if tree:
        return redirect(f'/tree-viewer.html?id={tree_id}')
    else:
        return jsonify({'error': 'Tree not found'}), 404
    
    # Option 2: Or redirect to your frontend with tree ID
    # return redirect(f'/index.html?tree={tree_id}')

@app.route('/uploads/<path:filename>')
def serve_upload(filename):
    """Serve uploaded files"""
    try:
        # Security check - prevent directory traversal
        if '..' in filename or filename.startswith('/'):
            return jsonify({'error': 'Invalid filename'}), 400
        
        file_path = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        if not os.path.exists(file_path):
            app.logger.warning(f"File not found: {filename}")
            return jsonify({'error': 'File not found'}), 404
        
        # Get proper mimetype
        mimetype, _ = mimetypes.guess_type(filename)
        if not mimetype:
            if filename.endswith('.mp4'):
                mimetype = 'video/mp4'
            elif filename.endswith('.pdf'):
                mimetype = 'application/pdf'
            else:
                mimetype = 'application/octet-stream'
        
        return send_from_directory(app.config['UPLOAD_FOLDER'], filename, mimetype=mimetype)
    except Exception as e:
        app.logger.error(f"Error serving file {filename}: {e}")
        return jsonify({'error': 'File not found'}), 404

@app.route('/api/drive-proxy/<file_id>')
def drive_proxy(file_id):
    """Proxy for Google Drive files"""
    return redirect(f'https://drive.google.com/file/d/{file_id}/preview')

# ============ AUTH ENDPOINTS ============
@app.route('/api/auth/login', methods=['POST', 'OPTIONS'])
def login():
    """Admin login endpoint"""
    if request.method == 'OPTIONS':
        return '', 200
        
    try:
        data = request.json
        if not data:
            return jsonify({'success': False, 'error': 'No data provided'}), 400
            
        email = data.get('email', '').lower().strip()
        password = data.get('password', '')
        ip_address = request.remote_addr
        user_agent = request.headers.get('User-Agent')
        
        app.logger.info(f"Login attempt: {email}")
        
        if verify_admin(email, password):
            # Get user details
            conn = sqlite3.connect(DATABASE)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute('SELECT id, name, role, permissions FROM admin_users WHERE email = ?', (email,))
            user = cursor.fetchone()
            conn.close()
            
            # Create session token
            session_token = hashlib.sha256(f"{email}{uuid.uuid4().hex}{time.time()}".encode()).hexdigest()
            
            # Store session
            conn = sqlite3.connect(DATABASE)
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO sessions (id, user_id, token, ip_address, user_agent, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            ''', (
                uuid.uuid4().hex,
                user['id'],
                session_token,
                ip_address,
                user_agent,
                datetime.now().isoformat(),
                (datetime.now().timestamp() + 86400)  # 24 hours
            ))
            conn.commit()
            conn.close()
            
            # Log activity
            log_activity(
                user_id=user['id'],
                action='login',
                entity_type='auth',
                entity_id=email,
                details={'ip': ip_address, 'user_agent': user_agent},
                ip_address=ip_address,
                user_agent=user_agent
            )
            
            return jsonify({
                'success': True,
                'message': 'Login successful',
                'email': email,
                'name': user['name'],
                'role': user['role'],
                'permissions': json.loads(user['permissions']) if user['permissions'] else [],
                'token': session_token
            })
        else:
            return jsonify({
                'success': False,
                'message': 'Invalid email or password'
            }), 401
            
    except Exception as e:
        app.logger.error(f"Login error: {e}")
        app.logger.error(traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/auth/logout', methods=['POST'])
def logout():
    """Admin logout endpoint"""
    try:
        data = request.json
        token = data.get('token')
        
        if token:
            conn = sqlite3.connect(DATABASE)
            cursor = conn.cursor()
            cursor.execute('DELETE FROM sessions WHERE token = ?', (token,))
            conn.commit()
            conn.close()
        
        return jsonify({
            'success': True,
            'message': 'Logout successful'
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/auth/verify', methods=['POST'])
def verify_token():
    """Verify session token"""
    try:
        data = request.json
        token = data.get('token')
        
        if not token:
            return jsonify({'valid': False}), 401
        
        conn = sqlite3.connect(DATABASE)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT s.*, u.email, u.name, u.role, u.permissions 
            FROM sessions s
            JOIN admin_users u ON s.user_id = u.id
            WHERE s.token = ? AND s.expires_at > ?
        ''', (token, time.time()))
        
        session = cursor.fetchone()
        conn.close()
        
        if session:
            return jsonify({
                'valid': True,
                'email': session['email'],
                'name': session['name'],
                'role': session['role'],
                'permissions': json.loads(session['permissions']) if session['permissions'] else []
            })
        else:
            return jsonify({'valid': False}), 401
            
    except Exception as e:
        return jsonify({'valid': False, 'error': str(e)}), 500

@app.route('/api/auth/change-password', methods=['POST'])
def change_password():
    """Change the logged-in admin's password. Body: {currentPassword, newPassword}"""
    try:
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        data = request.json or {}
        current = data.get('currentPassword', '')
        new = data.get('newPassword', '')
        if len(new) < 8:
            return jsonify({'success': False, 'error': 'New password must be at least 8 characters'}), 400
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        cursor.execute('''SELECT u.email FROM sessions s JOIN admin_users u ON s.user_id = u.id
                          WHERE s.token = ? AND s.expires_at > ?''', (token, time.time()))
        row = cursor.fetchone()
        conn.close()
        if not row:
            return jsonify({'success': False, 'error': 'Invalid or expired token'}), 401
        email = row[0]
        if not verify_admin(email, current):
            return jsonify({'success': False, 'error': 'Current password is wrong'}), 403
        conn = sqlite3.connect(DATABASE)
        conn.execute('UPDATE admin_users SET password_hash = ? WHERE email = ?', (generate_password_hash(new), email))
        conn.commit()
        conn.close()
        app.logger.info(f"Password changed: {email}")
        return jsonify({'success': True, 'message': 'Password changed'})
    except Exception as e:
        app.logger.error(f"Change password error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

# ============ CONTENT ENDPOINTS ============
@app.route('/api/content', methods=['GET'])
def get_all_content():
    """Get all content"""
    try:
        conn = sqlite3.connect(DATABASE)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        # Get filter parameters
        content_type = request.args.get('type')
        category = request.args.get('category')
        featured = request.args.get('featured')
        limit = request.args.get('limit', 100)
        offset = request.args.get('offset', 0)
        
        query = "SELECT * FROM content WHERE status = 'Active'"
        params = []
        
        if content_type and content_type != 'all':
            query += " AND type = ?"
            params.append(content_type)
        
        if category:
            query += " AND category = ?"
            params.append(category)
        
        if featured and featured.lower() == 'true':
            query += " AND featured = 1"
        
        query += " ORDER BY priority DESC, created_date DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])
        
        cursor.execute(query, params)
        
        rows = cursor.fetchall()
        content = []
        
        for row in rows:
            item = dict(row)
            item['displayDate'] = format_date(item['created_date'])
            item['date'] = item['created_date']
            item['displayUpdatedDate'] = format_date(item['updated_date']) if item['updated_date'] else item['displayDate']
            
            # Build media array from image_urls JSON
            media = []
            
            # Handle multiple images
            if item['image_urls']:
                try:
                    image_urls = json.loads(item['image_urls'])
                    for img_url in image_urls:
                        if img_url and isinstance(img_url, dict):
                            media.append({
                                'type': 'image',
                                'url': get_embeddable_url(img_url.get('url', '')),
                                'thumbnail': get_embeddable_url(img_url.get('thumbnail', img_url.get('url', ''))),
                                'size': img_url.get('size', 0),
                                'dimensions': img_url.get('dimensions', None)
                            })
                        elif img_url and isinstance(img_url, str):
                            media.append({
                                'type': 'image',
                                'url': get_embeddable_url(img_url),
                                'thumbnail': get_embeddable_url(img_url)
                            })
                except:
                    # Fallback for single image
                    if item['image_urls']:
                        media.append({
                            'type': 'image',
                            'url': get_embeddable_url(item['image_urls']),
                            'thumbnail': get_embeddable_url(item['image_urls'])
                        })
            
            # Handle video
            if item['video_url']:
                media.append({
                    'type': 'video',
                    'url': get_embeddable_url(item['video_url']),
                    'thumbnail': None
                })
            
            item['media'] = media
            
            # Parse tags
            if item['tags']:
                try:
                    item['tags'] = json.loads(item['tags'])
                except:
                    item['tags'] = item['tags'].split(',') if item['tags'] else []
            else:
                item['tags'] = []
            
            content.append(item)
        
        # Get total count for pagination
        cursor.execute("SELECT COUNT(*) FROM content WHERE status = 'Active'")
        total = cursor.fetchone()[0]
        
        conn.close()
        
        return jsonify({
            'content': content,
            'total': total,
            'limit': int(limit),
            'offset': int(offset)
        })
        
    except Exception as e:
        app.logger.error(f"Error getting content: {e}")
        app.logger.error(traceback.format_exc())
        return jsonify({'error': str(e)}), 500

@app.route('/api/content/<content_id>', methods=['GET'])
def get_content(content_id):
    """Get single content item"""
    try:
        conn = sqlite3.connect(DATABASE)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM content WHERE id = ? AND status = "Active"', (content_id,))
        row = cursor.fetchone()
        
        if not row:
            return jsonify({'error': 'Content not found'}), 404
        
        # Increment view count
        cursor.execute('UPDATE content SET views = views + 1 WHERE id = ?', (content_id,))
        conn.commit()
        
        item = dict(row)
        item['displayDate'] = format_date(item['created_date'])
        item['date'] = item['created_date']
        item['displayUpdatedDate'] = format_date(item['updated_date']) if item['updated_date'] else item['displayDate']
        
        # Build media array
        media = []
        if item['image_urls']:
            try:
                image_urls = json.loads(item['image_urls'])
                for img_url in image_urls:
                    if img_url:
                        media.append({
                            'type': 'image',
                            'url': get_embeddable_url(img_url.get('url', '')),
                            'thumbnail': get_embeddable_url(img_url.get('thumbnail', img_url.get('url', '')))
                        })
            except:
                if item['image_urls']:
                    media.append({
                        'type': 'image',
                        'url': get_embeddable_url(item['image_urls']),
                        'thumbnail': get_embeddable_url(item['image_urls'])
                    })
        
        if item['video_url']:
            media.append({
                'type': 'video',
                'url': get_embeddable_url(item['video_url'])
            })
        
        item['media'] = media
        
        # Parse tags
        if item['tags']:
            try:
                item['tags'] = json.loads(item['tags'])
            except:
                item['tags'] = item['tags'].split(',') if item['tags'] else []
        
        conn.close()
        
        return jsonify(item)
        
    except Exception as e:
        app.logger.error(f"Error getting content {content_id}: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/content', methods=['POST'])
def save_content():
    """Save new content"""
    try:
        data = request.json
        content_data = data.get('data', {})
        files = data.get('files', [])
        
        # Get admin info from token
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            return jsonify({'success': False, 'error': 'No token provided'}), 401
            
        admin_info = None
        if token:
            conn = sqlite3.connect(DATABASE)
            cursor = conn.cursor()
            cursor.execute('SELECT user_id FROM sessions WHERE token = ? AND expires_at > ?', (token, time.time()))
            session = cursor.fetchone()
            if session:
                cursor.execute('SELECT id, email FROM admin_users WHERE id = ?', (session[0],))
                admin_info = cursor.fetchone()
            conn.close()
            
        if not admin_info:
            return jsonify({'success': False, 'error': 'Invalid or expired token'}), 401
        
        content_id = content_data.get('id') or f"content-{uuid.uuid4().hex[:12]}"
        now = datetime.now().isoformat()
        
        image_urls = []
        video_url = content_data.get('videoUrl', '')
        media_type = ''
        file_count = 0
        
        # Process uploaded files
        for file_data in files:
            filename = file_data.get('name', f"file_{uuid.uuid4().hex}")
            file_type = file_data.get('type', '')
            base64_data = file_data.get('data', '')
            
            saved_file = save_base64_file(base64_data, filename)
            if saved_file:
                file_type_detected = saved_file.get('type', '')
                if file_type_detected == 'image':
                    image_urls.append({
                        'url': saved_file['url'],
                        'thumbnail': saved_file.get('thumbnail', saved_file['url']),
                        'size': saved_file.get('size', 0),
                        'dimensions': saved_file.get('dimensions', None)
                    })
                    media_type = 'image' if not media_type or media_type == 'image' else 'mixed'
                elif file_type_detected == 'video':
                    video_url = saved_file['url']
                    media_type = 'video' if not media_type or media_type == 'video' else 'mixed'
                file_count += 1
        
        # Convert image_urls to JSON
        image_urls_json = json.dumps(image_urls) if image_urls else ''
        
        # Parse tags
        tags = content_data.get('tags', [])
        if isinstance(tags, list):
            tags_json = json.dumps(tags)
        else:
            tags_json = tags
        
        # Save to database
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT OR REPLACE INTO content 
            (id, type, title, text, category, image_urls, video_url, created_date, 
             updated_date, status, media_type, file_count, style, priority, tags,
             author, featured, language, seo_title, seo_description, seo_keywords)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            content_id,
            content_data.get('type', 'post'),
            content_data.get('title', ''),
            content_data.get('text', ''),
            content_data.get('category', 'General'),
            image_urls_json,
            video_url,
            now,
            now,
            'Active',
            media_type,
            file_count,
            content_data.get('style', 'default'),
            content_data.get('priority', 0),
            tags_json,
            content_data.get('author', 'KC Jain'),
            content_data.get('featured', 0),
            content_data.get('language', 'en'),
            content_data.get('seo_title', ''),
            content_data.get('seo_description', ''),
            content_data.get('seo_keywords', '')
        ))
        
        conn.commit()
        conn.close()
        
        # Log activity
        if admin_info:
            log_activity(
                user_id=admin_info[0],
                action='create',
                entity_type='content',
                entity_id=content_id,
                details={'type': content_data.get('type'), 'title': content_data.get('title')}
            )
        
        app.logger.info(f"Content saved: {content_id}")
        
        return jsonify({
            'success': True,
            'message': 'Content saved successfully',
            'contentId': content_id,
            'imageUrls': [img['url'] for img in image_urls],
            'thumbnailUrls': [img.get('thumbnail', img['url']) for img in image_urls],
            'videoUrl': get_embeddable_url(video_url),
            'timestamp': now,
            'displayDate': format_date(now)
        })
        
    except Exception as e:
        app.logger.error(f"Error saving content: {e}")
        app.logger.error(traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/content/<content_id>', methods=['PUT'])
def update_content(content_id):
    """Update existing content"""
    try:
        data = request.json
        content_data = data.get('data', {})
        files = data.get('files', [])
        
        # Get admin info from token
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            return jsonify({'success': False, 'error': 'No token provided'}), 401
            
        admin_info = None
        if token:
            conn = sqlite3.connect(DATABASE)
            cursor = conn.cursor()
            cursor.execute('SELECT user_id FROM sessions WHERE token = ? AND expires_at > ?', (token, time.time()))
            session = cursor.fetchone()
            if session:
                cursor.execute('SELECT id, email FROM admin_users WHERE id = ?', (session[0],))
                admin_info = cursor.fetchone()
            conn.close()
            
        if not admin_info:
            return jsonify({'success': False, 'error': 'Invalid or expired token'}), 401
        
        now = datetime.now().isoformat()
        
        # Get existing content
        conn = sqlite3.connect(DATABASE)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM content WHERE id = ?', (content_id,))
        existing = cursor.fetchone()
        
        if not existing:
            return jsonify({'success': False, 'error': 'Content not found'}), 404
        
        # Process new uploaded files
        image_urls = []
        video_url = content_data.get('videoUrl', existing['video_url'] if existing else '')
        media_type = ''
        file_count = 0
        
        for file_data in files:
            filename = file_data.get('name', f"file_{uuid.uuid4().hex}")
            file_type = file_data.get('type', '')
            base64_data = file_data.get('data', '')
            
            saved_file = save_base64_file(base64_data, filename)
            if saved_file:
                file_type_detected = saved_file.get('type', '')
                if file_type_detected == 'image':
                    image_urls.append({
                        'url': saved_file['url'],
                        'thumbnail': saved_file.get('thumbnail', saved_file['url']),
                        'size': saved_file.get('size', 0),
                        'dimensions': saved_file.get('dimensions', None)
                    })
                elif file_type_detected == 'video':
                    video_url = saved_file['url']
                file_count += 1
        
        # If no new images, keep existing ones
        if not image_urls and existing and existing['image_urls']:
            try:
                existing_images = json.loads(existing['image_urls'])
                if isinstance(existing_images, list):
                    image_urls = existing_images
            except:
                pass
        
        # Convert image_urls to JSON
        image_urls_json = json.dumps(image_urls) if image_urls else ''
        
        # Parse tags
        tags = content_data.get('tags', [])
        if isinstance(tags, list):
            tags_json = json.dumps(tags)
        else:
            tags_json = tags if tags else existing['tags']
        
        cursor.execute('''
            UPDATE content SET
                type = ?,
                title = ?,
                text = ?,
                category = ?,
                image_urls = ?,
                video_url = ?,
                updated_date = ?,
                media_type = ?,
                file_count = ?,
                style = ?,
                priority = ?,
                tags = ?,
                author = ?,
                featured = ?,
                language = ?,
                seo_title = ?,
                seo_description = ?,
                seo_keywords = ?
            WHERE id = ?
        ''', (
            content_data.get('type', existing['type']),
            content_data.get('title', existing['title']),
            content_data.get('text', existing['text']),
            content_data.get('category', existing['category']),
            image_urls_json,
            video_url,
            now,
            media_type or existing['media_type'],
            file_count or existing['file_count'],
            content_data.get('style', existing['style']),
            content_data.get('priority', existing['priority']),
            tags_json,
            content_data.get('author', existing['author']),
            content_data.get('featured', existing['featured']),
            content_data.get('language', existing['language']),
            content_data.get('seo_title', existing['seo_title']),
            content_data.get('seo_description', existing['seo_description']),
            content_data.get('seo_keywords', existing['seo_keywords']),
            content_id
        ))
        
        conn.commit()
        conn.close()
        
        # Log activity
        if admin_info:
            log_activity(
                user_id=admin_info[0],
                action='update',
                entity_type='content',
                entity_id=content_id,
                details={'type': content_data.get('type'), 'title': content_data.get('title')}
            )
        
        app.logger.info(f"Content updated: {content_id}")
        
        return jsonify({
            'success': True,
            'message': 'Content updated successfully',
            'contentId': content_id,
            'timestamp': now
        })
        
    except Exception as e:
        app.logger.error(f"Error updating content {content_id}: {e}")
        app.logger.error(traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/content/<content_id>', methods=['DELETE'])
def delete_content(content_id):
    """Delete content (soft delete)"""
    try:
        # Get admin info from token
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            return jsonify({'success': False, 'error': 'No token provided'}), 401
            
        admin_info = None
        if token:
            conn = sqlite3.connect(DATABASE)
            cursor = conn.cursor()
            cursor.execute('SELECT user_id FROM sessions WHERE token = ? AND expires_at > ?', (token, time.time()))
            session = cursor.fetchone()
            if session:
                cursor.execute('SELECT id, email FROM admin_users WHERE id = ?', (session[0],))
                admin_info = cursor.fetchone()
            conn.close()
            
        if not admin_info:
            return jsonify({'success': False, 'error': 'Invalid or expired token'}), 401
        
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        
        cursor.execute('UPDATE content SET status = "Inactive" WHERE id = ?', (content_id,))
        conn.commit()
        conn.close()
        
        # Log activity
        if admin_info:
            log_activity(
                user_id=admin_info[0],
                action='delete',
                entity_type='content',
                entity_id=content_id
            )
        
        app.logger.info(f"Content deleted: {content_id}")
        
        return jsonify({
            'success': True,
            'message': 'Content deleted successfully',
            'contentId': content_id
        })
        
    except Exception as e:
        app.logger.error(f"Error deleting content {content_id}: {e}")
        app.logger.error(traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/newspapers', methods=['GET'])
def get_all_newspapers():
    """Get all newspaper cuttings"""
    try:
        conn = sqlite3.connect(DATABASE)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        limit = request.args.get('limit', 100)
        offset = request.args.get('offset', 0)
        
        query = "SELECT * FROM newspapers WHERE status = 'Active' ORDER BY date DESC LIMIT ? OFFSET ?"
        cursor.execute(query, (limit, offset))
        
        rows = cursor.fetchall()
        newspapers = []
        
        for row in rows:
            item = dict(row)
            item['displayDate'] = format_date(item['date'])
            # Ensure image URL is valid - check if file exists
            if not item['image_url'] or item['image_url'] == 'undefined' or item['image_url'] == 'null':
                item['image_url'] = '/uploads/newspapers/default-newspaper.jpg'
            else:
                # Check if the file actually exists
                file_path = item['image_url'].replace('/uploads/', '')
                full_path = os.path.join(app.config['UPLOAD_FOLDER'], file_path)
                if not os.path.exists(full_path):
                    app.logger.warning(f"Newspaper image not found: {full_path}, using default")
                    item['image_url'] = '/uploads/newspapers/default-newspaper.jpg'
            
            newspapers.append(item)
        
        cursor.execute("SELECT COUNT(*) FROM newspapers WHERE status = 'Active'")
        total = cursor.fetchone()[0]
        
        conn.close()
        
        return jsonify({
            'newspapers': newspapers,
            'total': total
        })
        
    except Exception as e:
        app.logger.error(f"Error getting newspapers: {e}")
        app.logger.error(traceback.format_exc())
        return jsonify({'error': str(e)}), 500
    
@app.route('/api/newspapers/<newspaper_id>', methods=['GET'])
def get_newspaper(newspaper_id):
    """Get single newspaper cutting"""
    try:
        conn = sqlite3.connect(DATABASE)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM newspapers WHERE id = ? AND status = "Active"', (newspaper_id,))
        row = cursor.fetchone()
        
        if not row:
            return jsonify({'error': 'Newspaper not found'}), 404
        
        # Increment view count
        cursor.execute('UPDATE newspapers SET views = views + 1 WHERE id = ?', (newspaper_id,))
        conn.commit()
        
        item = dict(row)
        item['displayDate'] = format_date(item['date'])
        
        conn.close()
        
        return jsonify(item)
        
    except Exception as e:
        app.logger.error(f"Error getting newspaper {newspaper_id}: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/newspapers', methods=['POST'])
def save_newspaper():
    """Save new newspaper cutting"""
    try:
        data = request.json
        newspaper_data = data.get('data', {})
        files = data.get('files', [])
        
        # Get admin info from token
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            return jsonify({'success': False, 'error': 'No token provided'}), 401
            
        admin_info = None
        if token:
            conn = sqlite3.connect(DATABASE)
            cursor = conn.cursor()
            cursor.execute('SELECT user_id FROM sessions WHERE token = ? AND expires_at > ?', (token, time.time()))
            session = cursor.fetchone()
            if session:
                cursor.execute('SELECT id, email FROM admin_users WHERE id = ?', (session[0],))
                admin_info = cursor.fetchone()
            conn.close()
            
        if not admin_info:
            return jsonify({'success': False, 'error': 'Invalid or expired token'}), 401
        
        newspaper_id = newspaper_data.get('id') or f"news-{uuid.uuid4().hex[:12]}"
        now = datetime.now().isoformat()
        
        image_url = None
        
        # Process uploaded files
        for file_data in files:
            filename = file_data.get('name', 'newspaper.jpg')
            base64_data = file_data.get('data', '')
            
            saved_file = save_base64_file(base64_data, filename, 'newspapers')
            if saved_file and saved_file.get('type') == 'image':
                image_url = saved_file['url']
                break
        
        if not image_url:
            return jsonify({'success': False, 'error': 'Newspaper image is required'}), 400
        
        # Save to database
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT OR REPLACE INTO newspapers (id, name, date, title, caption, image_url, created_date, updated_date)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            newspaper_id,
            newspaper_data.get('name', ''),
            newspaper_data.get('date', now),
            newspaper_data.get('title', ''),
            newspaper_data.get('caption', ''),
            image_url,
            now,
            now
        ))
        
        conn.commit()
        conn.close()
        
        # Log activity
        if admin_info:
            log_activity(
                user_id=admin_info[0],
                action='create',
                entity_type='newspaper',
                entity_id=newspaper_id,
                details={'name': newspaper_data.get('name'), 'date': newspaper_data.get('date')}
            )
        
        app.logger.info(f"Newspaper saved: {newspaper_id}")
        
        return jsonify({
            'success': True,
            'message': 'Newspaper cutting saved successfully',
            'newspaperId': newspaper_id,
            'imageUrl': image_url,
            'timestamp': now,
            'displayDate': format_date(newspaper_data.get('date', now))
        })
        
    except Exception as e:
        app.logger.error(f"Error saving newspaper: {e}")
        app.logger.error(traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/newspapers/<newspaper_id>', methods=['PUT'])
def update_newspaper(newspaper_id):
    """Update existing newspaper cutting"""
    try:
        data = request.json
        newspaper_data = data.get('data', {})
        files = data.get('files', [])
        
        # Get admin info from token
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            return jsonify({'success': False, 'error': 'No token provided'}), 401
            
        admin_info = None
        if token:
            conn = sqlite3.connect(DATABASE)
            cursor = conn.cursor()
            cursor.execute('SELECT user_id FROM sessions WHERE token = ? AND expires_at > ?', (token, time.time()))
            session = cursor.fetchone()
            if session:
                cursor.execute('SELECT id, email FROM admin_users WHERE id = ?', (session[0],))
                admin_info = cursor.fetchone()
            conn.close()
            
        if not admin_info:
            return jsonify({'success': False, 'error': 'Invalid or expired token'}), 401
        
        now = datetime.now().isoformat()
        
        # Get existing newspaper
        conn = sqlite3.connect(DATABASE)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM newspapers WHERE id = ?', (newspaper_id,))
        existing = cursor.fetchone()
        
        if not existing:
            return jsonify({'success': False, 'error': 'Newspaper not found'}), 404
        
        image_url = existing['image_url']
        
        # Process new uploaded files
        for file_data in files:
            filename = file_data.get('name', 'newspaper.jpg')
            base64_data = file_data.get('data', '')
            
            saved_file = save_base64_file(base64_data, filename, 'newspapers')
            if saved_file and saved_file.get('type') == 'image':
                # Delete old image if it exists and is not the same as new
                if image_url and '/uploads/' in image_url and not image_url.startswith('data:'):
                    old_path = image_url.replace('/uploads/', '')
                    full_old_path = os.path.join(app.config['UPLOAD_FOLDER'], old_path)
                    if os.path.exists(full_old_path):
                        try:
                            os.remove(full_old_path)
                            app.logger.info(f"Deleted old newspaper image: {full_old_path}")
                        except Exception as e:
                            app.logger.error(f"Error deleting old image: {e}")
                image_url = saved_file['url']
                break
        
        # If no new image, use existing
        if not image_url and newspaper_data.get('existingImageUrl'):
            image_url = newspaper_data.get('existingImageUrl')
        
        cursor.execute('''
            UPDATE newspapers SET
                name = ?,
                date = ?,
                title = ?,
                caption = ?,
                image_url = ?,
                updated_date = ?
            WHERE id = ?
        ''', (
            newspaper_data.get('name', existing['name']),
            newspaper_data.get('date', existing['date']),
            newspaper_data.get('title', existing['title']),
            newspaper_data.get('caption', existing['caption']),
            image_url,
            now,
            newspaper_id
        ))
        
        conn.commit()
        conn.close()
        
        # Log activity
        if admin_info:
            log_activity(
                user_id=admin_info[0],
                action='update',
                entity_type='newspaper',
                entity_id=newspaper_id,
                details={'name': newspaper_data.get('name')}
            )
        
        app.logger.info(f"Newspaper updated: {newspaper_id}")
        
        return jsonify({
            'success': True,
            'message': 'Newspaper cutting updated successfully',
            'newspaperId': newspaper_id,
            'imageUrl': image_url,
            'timestamp': now
        })
        
    except Exception as e:
        app.logger.error(f"Error updating newspaper {newspaper_id}: {e}")
        app.logger.error(traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/newspapers/<newspaper_id>', methods=['DELETE'])
def delete_newspaper(newspaper_id):
    """Delete newspaper cutting (soft delete)"""
    try:
        # Get admin info from token
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            return jsonify({'success': False, 'error': 'No token provided'}), 401
            
        admin_info = None
        if token:
            conn = sqlite3.connect(DATABASE)
            cursor = conn.cursor()
            cursor.execute('SELECT user_id FROM sessions WHERE token = ? AND expires_at > ?', (token, time.time()))
            session = cursor.fetchone()
            if session:
                cursor.execute('SELECT id, email FROM admin_users WHERE id = ?', (session[0],))
                admin_info = cursor.fetchone()
            conn.close()
            
        if not admin_info:
            return jsonify({'success': False, 'error': 'Invalid or expired token'}), 401
        
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        
        cursor.execute('UPDATE newspapers SET status = "Inactive" WHERE id = ?', (newspaper_id,))
        conn.commit()
        conn.close()
        
        # Log activity
        if admin_info:
            log_activity(
                user_id=admin_info[0],
                action='delete',
                entity_type='newspaper',
                entity_id=newspaper_id
            )
        
        app.logger.info(f"Newspaper deleted: {newspaper_id}")
        
        return jsonify({
            'success': True,
            'message': 'Newspaper cutting deleted successfully',
            'newspaperId': newspaper_id
        })
        
    except Exception as e:
        app.logger.error(f"Error deleting newspaper {newspaper_id}: {e}")
        app.logger.error(traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

# ============ BOOKS ENDPOINTS ============
@app.route('/api/books', methods=['GET'])
def get_all_books():
    """Get all books and resources"""
    try:
        conn = sqlite3.connect(DATABASE)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        # Get filter parameters
        category = request.args.get('category')
        limit = request.args.get('limit', 100)
        offset = request.args.get('offset', 0)
        
        query = "SELECT * FROM books WHERE status = 'Active'"
        params = []
        
        if category:
            query += " AND category = ?"
            params.append(category)
        
        query += " ORDER BY created_date DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])
        
        cursor.execute(query, params)
        
        rows = cursor.fetchall()
        books = [dict(row) for row in rows]
        
        # Get total count
        cursor.execute("SELECT COUNT(*) FROM books WHERE status = 'Active'")
        total = cursor.fetchone()[0]
        
        conn.close()
        
        return jsonify({
            'books': books,
            'total': total
        })
        
    except Exception as e:
        app.logger.error(f"Error getting books: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/books/<book_id>', methods=['GET'])
def get_book(book_id):
    """Get single book/resource"""
    try:
        conn = sqlite3.connect(DATABASE)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM books WHERE id = ? AND status = "Active"', (book_id,))
        row = cursor.fetchone()
        
        if not row:
            return jsonify({'error': 'Book not found'}), 404
        
        # Increment view count
        cursor.execute('UPDATE books SET views = views + 1 WHERE id = ?', (book_id,))
        conn.commit()
        
        book = dict(row)
        conn.close()
        
        return jsonify(book)
        
    except Exception as e:
        app.logger.error(f"Error getting book {book_id}: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/books', methods=['POST'])
def save_book():
    """Save new book/resource"""
    try:
        data = request.json
        
        # Get admin info from token
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            return jsonify({'success': False, 'error': 'No token provided'}), 401
            
        admin_info = None
        if token:
            conn = sqlite3.connect(DATABASE)
            cursor = conn.cursor()
            cursor.execute('SELECT user_id FROM sessions WHERE token = ? AND expires_at > ?', (token, time.time()))
            session = cursor.fetchone()
            if session:
                cursor.execute('SELECT id, email FROM admin_users WHERE id = ?', (session[0],))
                admin_info = cursor.fetchone()
            conn.close()
            
        if not admin_info:
            return jsonify({'success': False, 'error': 'Invalid or expired token'}), 401
        
        book_id = f"book-{uuid.uuid4().hex[:12]}"
        now = datetime.now().isoformat()
        
        # Save to database
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT INTO books (id, title, url, author, description, category, created_date, updated_date)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            book_id,
            data.get('title', ''),
            data.get('url', ''),
            data.get('author', ''),
            data.get('description', ''),
            data.get('category', 'legal'),
            now,
            now
        ))
        
        conn.commit()
        conn.close()
        
        # Log activity
        if admin_info:
            log_activity(
                user_id=admin_info[0],
                action='create',
                entity_type='book',
                entity_id=book_id,
                details={'title': data.get('title'), 'category': data.get('category')}
            )
        
        app.logger.info(f"Book saved: {book_id}")
        
        return jsonify({
            'success': True,
            'message': 'Book/Resource saved successfully',
            'bookId': book_id,
            'timestamp': now
        })
        
    except Exception as e:
        app.logger.error(f"Error saving book: {e}")
        app.logger.error(traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/books/<book_id>', methods=['PUT'])
def update_book(book_id):
    """Update existing book/resource"""
    try:
        data = request.json
        
        # Get admin info from token
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            return jsonify({'success': False, 'error': 'No token provided'}), 401
            
        admin_info = None
        if token:
            conn = sqlite3.connect(DATABASE)
            cursor = conn.cursor()
            cursor.execute('SELECT user_id FROM sessions WHERE token = ? AND expires_at > ?', (token, time.time()))
            session = cursor.fetchone()
            if session:
                cursor.execute('SELECT id, email FROM admin_users WHERE id = ?', (session[0],))
                admin_info = cursor.fetchone()
            conn.close()
            
        if not admin_info:
            return jsonify({'success': False, 'error': 'Invalid or expired token'}), 401
        
        now = datetime.now().isoformat()
        
        # Get existing book
        conn = sqlite3.connect(DATABASE)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM books WHERE id = ?', (book_id,))
        existing = cursor.fetchone()
        
        if not existing:
            return jsonify({'success': False, 'error': 'Book not found'}), 404
        
        cursor.execute('''
            UPDATE books SET
                title = ?,
                url = ?,
                author = ?,
                description = ?,
                category = ?,
                updated_date = ?
            WHERE id = ?
        ''', (
            data.get('title', existing['title']),
            data.get('url', existing['url']),
            data.get('author', existing['author']),
            data.get('description', existing['description']),
            data.get('category', existing['category']),
            now,
            book_id
        ))
        
        conn.commit()
        conn.close()
        
        # Log activity
        if admin_info:
            log_activity(
                user_id=admin_info[0],
                action='update',
                entity_type='book',
                entity_id=book_id,
                details={'title': data.get('title')}
            )
        
        app.logger.info(f"Book updated: {book_id}")
        
        return jsonify({
            'success': True,
            'message': 'Book/Resource updated successfully',
            'bookId': book_id,
            'timestamp': now
        })
        
    except Exception as e:
        app.logger.error(f"Error updating book {book_id}: {e}")
        app.logger.error(traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/books/<book_id>', methods=['DELETE'])
def delete_book(book_id):
    """Delete book/resource (soft delete)"""
    try:
        # Get admin info from token
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            return jsonify({'success': False, 'error': 'No token provided'}), 401
            
        admin_info = None
        if token:
            conn = sqlite3.connect(DATABASE)
            cursor = conn.cursor()
            cursor.execute('SELECT user_id FROM sessions WHERE token = ? AND expires_at > ?', (token, time.time()))
            session = cursor.fetchone()
            if session:
                cursor.execute('SELECT id, email FROM admin_users WHERE id = ?', (session[0],))
                admin_info = cursor.fetchone()
            conn.close()
            
        if not admin_info:
            return jsonify({'success': False, 'error': 'Invalid or expired token'}), 401
        
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        
        cursor.execute('UPDATE books SET status = "Inactive" WHERE id = ?', (book_id,))
        conn.commit()
        conn.close()
        
        # Log activity
        if admin_info:
            log_activity(
                user_id=admin_info[0],
                action='delete',
                entity_type='book',
                entity_id=book_id
            )
        
        app.logger.info(f"Book deleted: {book_id}")
        
        return jsonify({
            'success': True,
            'message': 'Book/Resource deleted successfully',
            'bookId': book_id
        })
        
    except Exception as e:
        app.logger.error(f"Error deleting book {book_id}: {e}")
        app.logger.error(traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/appointments', methods=['GET'])
def get_all_appointments():
    """Get all appointments (admin only)"""
    try:
        # Check admin auth
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            return jsonify({'error': 'Unauthorized'}), 401
        
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        cursor.execute('SELECT user_id FROM sessions WHERE token = ? AND expires_at > ?', (token, time.time()))
        session = cursor.fetchone()
        
        if not session:
            return jsonify({'error': 'Invalid token'}), 401
        
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        status = request.args.get('status')
        limit = request.args.get('limit', 100)
        offset = request.args.get('offset', 0)
        
        query = "SELECT * FROM appointments WHERE status != 'Deleted'"
        params = []
        
        if status:
            query += " AND status = ?"
            params.append(status)
        
        query += " ORDER BY created_date DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])
        
        cursor.execute(query, params)
        
        rows = cursor.fetchall()
        appointments = []
        
        for row in rows:
            item = dict(row)
            item['displayDate'] = format_date(item['date'])
            item['displayCreated'] = format_date(item['created_date'])
            appointments.append(item)
        
        # Get total count
        if status:
            cursor.execute("SELECT COUNT(*) FROM appointments WHERE status != 'Deleted' AND status = ?", (status,))
        else:
            cursor.execute("SELECT COUNT(*) FROM appointments WHERE status != 'Deleted'")
        total = cursor.fetchone()[0]
        
        conn.close()
        
        return jsonify({
            'appointments': appointments,
            'total': total
        })
        
    except Exception as e:
        app.logger.error(f"Error getting appointments: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/requests', methods=['GET'])
def get_all_requests():
    """Get all general requests (admin only)"""
    try:
        # Check admin auth
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            return jsonify({'error': 'Unauthorized'}), 401
        
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        cursor.execute('SELECT user_id FROM sessions WHERE token = ? AND expires_at > ?', (token, time.time()))
        session = cursor.fetchone()
        
        if not session:
            return jsonify({'error': 'Invalid token'}), 401
        
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        status = request.args.get('status')
        limit = request.args.get('limit', 100)
        offset = request.args.get('offset', 0)
        
        query = "SELECT * FROM requests WHERE status != 'Deleted'"
        params = []
        
        if status:
            query += " AND status = ?"
            params.append(status)
        
        query += " ORDER BY created_date DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])
        
        cursor.execute(query, params)
        
        rows = cursor.fetchall()
        requests = []
        
        for row in rows:
            item = dict(row)
            item['displayCreated'] = format_date(item['created_date'])
            requests.append(item)
        
        # Get total count
        if status:
            cursor.execute("SELECT COUNT(*) FROM requests WHERE status != 'Deleted' AND status = ?", (status,))
        else:
            cursor.execute("SELECT COUNT(*) FROM requests WHERE status != 'Deleted'")
        total = cursor.fetchone()[0]
        
        conn.close()
        
        return jsonify({
            'requests': requests,
            'total': total
        })
        
    except Exception as e:
        app.logger.error(f"Error getting requests: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/appointments', methods=['POST'])
def create_appointment():
    """Create new appointment request"""
    try:
        data = request.json
        appointment_id = f"app-{uuid.uuid4().hex[:12]}"
        now = datetime.now().isoformat()
        
        # Validate required fields
        required_fields = ['name', 'email', 'phone', 'date', 'matter']
        for field in required_fields:
            if not data.get(field):
                return jsonify({'success': False, 'error': f'{field} is required'}), 400
        
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT INTO appointments (id, name, email, phone, date, time, type, matter, created_date, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            appointment_id,
            data.get('name', ''),
            data.get('email', ''),
            data.get('phone', ''),
            data.get('date', ''),
            data.get('time', ''),
            data.get('type', 'in-person'),
            data.get('matter', ''),
            now,
            'Pending'
        ))
        
        conn.commit()
        
        # Get the inserted appointment
        cursor.execute('SELECT * FROM appointments WHERE id = ?', (appointment_id,))
        appointment = cursor.fetchone()
        
        conn.close()
        
        # Send email notification for consultation requests only
        if appointment:
            appointment_dict = {
                'id': appointment_id,
                'name': data.get('name'),
                'email': data.get('email'),
                'phone': data.get('phone'),
                'date': data.get('date'),
                'time': data.get('time'),
                'type': data.get('type'),
                'matter': data.get('matter')
            }
            send_consultation_notification(appointment_dict)
        
        app.logger.info(f"Appointment created: {appointment_id} - {data.get('name')}")
        
        return jsonify({
            'success': True,
            'message': 'Appointment request submitted successfully. We will contact you soon.',
            'appointmentId': appointment_id,
            'timestamp': now
        })
        
    except Exception as e:
        app.logger.error(f"Error creating appointment: {e}")
        app.logger.error(traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/appointments/<appointment_id>', methods=['DELETE'])
def delete_appointment(appointment_id):
    """Delete appointment (admin only)"""
    try:
        # Get admin info from token
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            return jsonify({'success': False, 'error': 'No token provided'}), 401
            
        admin_info = None
        if token:
            conn = sqlite3.connect(DATABASE)
            cursor = conn.cursor()
            cursor.execute('SELECT user_id FROM sessions WHERE token = ? AND expires_at > ?', (token, time.time()))
            session = cursor.fetchone()
            if session:
                cursor.execute('SELECT id, email FROM admin_users WHERE id = ?', (session[0],))
                admin_info = cursor.fetchone()
            conn.close()
            
        if not admin_info:
            return jsonify({'success': False, 'error': 'Invalid or expired token'}), 401
        
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        
        # Soft delete (update status)
        cursor.execute('UPDATE appointments SET status = "Deleted" WHERE id = ?', (appointment_id,))
        conn.commit()
        conn.close()
        
        # Log activity
        if admin_info:
            log_activity(
                user_id=admin_info[0],
                action='delete',
                entity_type='appointment',
                entity_id=appointment_id
            )
        
        app.logger.info(f"Appointment deleted: {appointment_id}")
        
        return jsonify({
            'success': True,
            'message': 'Appointment deleted successfully',
            'appointmentId': appointment_id
        })
        
    except Exception as e:
        app.logger.error(f"Error deleting appointment {appointment_id}: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/requests/<request_id>', methods=['DELETE'])
def delete_request(request_id):
    """Delete request (admin only)"""
    try:
        # Get admin info from token
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            return jsonify({'success': False, 'error': 'No token provided'}), 401
            
        admin_info = None
        if token:
            conn = sqlite3.connect(DATABASE)
            cursor = conn.cursor()
            cursor.execute('SELECT user_id FROM sessions WHERE token = ? AND expires_at > ?', (token, time.time()))
            session = cursor.fetchone()
            if session:
                cursor.execute('SELECT id, email FROM admin_users WHERE id = ?', (session[0],))
                admin_info = cursor.fetchone()
            conn.close()
            
        if not admin_info:
            return jsonify({'success': False, 'error': 'Invalid or expired token'}), 401
        
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        
        # Soft delete (update status)
        cursor.execute('UPDATE requests SET status = "Deleted" WHERE id = ?', (request_id,))
        conn.commit()
        conn.close()
        
        # Log activity
        if admin_info:
            log_activity(
                user_id=admin_info[0],
                action='delete',
                entity_type='request',
                entity_id=request_id
            )
        
        app.logger.info(f"Request deleted: {request_id}")
        
        return jsonify({
            'success': True,
            'message': 'Request deleted successfully',
            'requestId': request_id
        })
        
    except Exception as e:
        app.logger.error(f"Error deleting request {request_id}: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/appointments/<appointment_id>', methods=['PUT'])
def update_appointment(appointment_id):
    """Update appointment status (admin only)"""
    try:
        # Check admin auth
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            return jsonify({'success': False, 'error': 'Unauthorized'}), 401
        
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        cursor.execute('SELECT user_id FROM sessions WHERE token = ? AND expires_at > ?', (token, time.time()))
        session = cursor.fetchone()
        
        if not session:
            conn.close()
            return jsonify({'success': False, 'error': 'Invalid token'}), 401
        
        data = request.json
        status = data.get('status')
        notes = data.get('notes')
        
        if status:
            cursor.execute('UPDATE appointments SET status = ?, notes = ? WHERE id = ?', 
                         (status, notes, appointment_id))
        else:
            cursor.execute('UPDATE appointments SET notes = ? WHERE id = ?', (notes, appointment_id))
        
        conn.commit()
        conn.close()
        
        app.logger.info(f"Appointment updated: {appointment_id} - Status: {status}")
        
        return jsonify({
            'success': True,
            'message': 'Appointment updated successfully',
            'appointmentId': appointment_id
        })
        
    except Exception as e:
        app.logger.error(f"Error updating appointment {appointment_id}: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/requests', methods=['POST'])
def create_request():
    """Create new general request"""
    try:
        data = request.json
        request_id = f"req-{uuid.uuid4().hex[:12]}"
        now = datetime.now().isoformat()
        
        # Validate required fields
        required_fields = ['name', 'email', 'subject', 'message']
        for field in required_fields:
            if not data.get(field):
                return jsonify({'success': False, 'error': f'{field} is required'}), 400
        
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT INTO requests (id, name, email, phone, subject, message, created_date, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            request_id,
            data.get('name', ''),
            data.get('email', ''),
            data.get('phone', ''),
            data.get('subject', ''),
            data.get('message', ''),
            now,
            'Pending'
        ))
        
        conn.commit()
        conn.close()
        
        app.logger.info(f"Request created: {request_id} - {data.get('subject')}")
        
        return jsonify({
            'success': True,
            'message': 'Your message has been sent successfully. We will get back to you soon.',
            'requestId': request_id,
            'timestamp': now
        })
        
    except Exception as e:
        app.logger.error(f"Error creating request: {e}")
        app.logger.error(traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/requests/<request_id>', methods=['PUT'])
def update_request(request_id):
    """Update request status with response (admin only)"""
    try:
        # Check admin auth
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            return jsonify({'success': False, 'error': 'Unauthorized'}), 401
        
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        cursor.execute('SELECT user_id FROM sessions WHERE token = ? AND expires_at > ?', (token, time.time()))
        session = cursor.fetchone()
        
        if not session:
            conn.close()
            return jsonify({'success': False, 'error': 'Invalid token'}), 401
        
        data = request.json
        status = data.get('status')
        response = data.get('response')
        
        if status:
            cursor.execute('UPDATE requests SET status = ?, response = ? WHERE id = ?', 
                         (status, response, request_id))
        else:
            cursor.execute('UPDATE requests SET response = ? WHERE id = ?', (response, request_id))
        
        conn.commit()
        conn.close()
        
        app.logger.info(f"Request updated: {request_id} - Status: {status}")
        
        return jsonify({
            'success': True,
            'message': 'Request updated successfully',
            'requestId': request_id
        })
        
    except Exception as e:
        app.logger.error(f"Error updating request {request_id}: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500


# ============ QR CODE ENDPOINTS ============
@app.route('/api/qr', methods=['GET'])
def get_all_qr():
    """Get all QR data"""
    try:
        conn = sqlite3.connect(DATABASE)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        # Get filter parameters
        health_status = request.args.get('health')
        location = request.args.get('location')
        limit = request.args.get('limit', 100)
        offset = request.args.get('offset', 0)
        
        query = "SELECT * FROM qr_data WHERE status = 'Active'"
        params = []
        
        if health_status:
            query += " AND health_status = ?"
            params.append(health_status)
        
        if location:
            query += " AND location LIKE ?"
            params.append(f'%{location}%')
        
        query += " ORDER BY created_date DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])
        
        cursor.execute(query, params)
        
        rows = cursor.fetchall()
        qr_list = []
        
        for row in rows:
            item = dict(row)
            item['displayPlantedDate'] = format_date(item['planted_date'])
            item['displayCreatedDate'] = format_date(item['created_date'])
            item['displayLastMaintenance'] = format_date(item['last_maintenance'])
            item['displayNextMaintenance'] = format_date(item['next_maintenance'])
            item['plantedDate'] = item['planted_date']
            item['createdDate'] = item['created_date']
            
            # Parse tree image URLs JSON
            if item['tree_image_urls']:
                try:
                    tree_images = json.loads(item['tree_image_urls'])
                    item['treeImages'] = tree_images
                    
                    # Create media array for frontend
                    media = []
                    for img in tree_images:
                        media.append({
                            'type': 'image',
                            'url': img.get('url', ''),
                            'thumbnail': img.get('thumbnail', img.get('url', ''))
                        })
                    if item['tree_video_url']:
                        media.append({
                            'type': 'video',
                            'url': item['tree_video_url']
                        })
                    item['media'] = media
                except:
                    item['treeImages'] = []
                    item['media'] = []
            else:
                item['treeImages'] = []
                item['media'] = []
            
            qr_list.append(item)
        
        # Get total count
        cursor.execute("SELECT COUNT(*) FROM qr_data WHERE status = 'Active'")
        total = cursor.fetchone()[0]
        
        conn.close()
        
        return jsonify({
            'qrData': qr_list,
            'total': total,
            'limit': int(limit),
            'offset': int(offset)
        })
        
    except Exception as e:
        app.logger.error(f"Error getting QR data: {e}")
        app.logger.error(traceback.format_exc())
        return jsonify({'error': str(e)}), 500

@app.route('/api/qr/<qr_id>', methods=['GET'])
def get_qr(qr_id):
    """Get single QR data"""
    try:
        conn = sqlite3.connect(DATABASE)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM qr_data WHERE id = ? AND status = "Active"', (qr_id,))
        row = cursor.fetchone()
        
        if not row:
            return jsonify({'error': 'QR data not found'}), 404
        
        # Count a scan only when the public tree page asks (admin previews pass ?count=0)
        if request.args.get('count', '1') != '0':
            cursor.execute('UPDATE qr_data SET qr_scan_count = qr_scan_count + 1 WHERE id = ?', (qr_id,))
            conn.commit()
        
        item = dict(row)
        item['displayPlantedDate'] = format_date(item['planted_date'])
        item['displayCreatedDate'] = format_date(item['created_date'])
        item['displayLastMaintenance'] = format_date(item['last_maintenance'])
        item['displayNextMaintenance'] = format_date(item['next_maintenance'])
        
        # Parse tree image URLs JSON
        if item['tree_image_urls']:
            try:
                tree_images = json.loads(item['tree_image_urls'])
                item['treeImages'] = tree_images
                
                # Create media array
                media = []
                for img in tree_images:
                    media.append({
                        'type': 'image',
                        'url': img.get('url', ''),
                        'thumbnail': img.get('thumbnail', img.get('url', ''))
                    })
                if item['tree_video_url']:
                    media.append({
                        'type': 'video',
                        'url': item['tree_video_url']
                    })
                item['media'] = media
            except:
                item['treeImages'] = []
                item['media'] = []
        else:
            item['treeImages'] = []
            item['media'] = []
        
        conn.close()
        
        return jsonify(item)
        
    except Exception as e:
        app.logger.error(f"Error getting QR data {qr_id}: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/qr', methods=['POST'])
def generate_qr():
    """Generate QR code for tree with ALL data inside QR"""
    try:
        data = request.json
        qr_data = data.get('data', {})
        files = data.get('files', [])
        
        # Get admin info from token
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            return jsonify({'success': False, 'error': 'No token provided'}), 401
            
        admin_info = None
        if token:
            conn = sqlite3.connect(DATABASE)
            cursor = conn.cursor()
            cursor.execute('SELECT user_id FROM sessions WHERE token = ? AND expires_at > ?', (token, time.time()))
            session = cursor.fetchone()
            if session:
                cursor.execute('SELECT id, email FROM admin_users WHERE id = ?', (session[0],))
                admin_info = cursor.fetchone()
            conn.close()
            
        if not admin_info:
            return jsonify({'success': False, 'error': 'Invalid or expired token'}), 401
        
        qr_id = f"TREE-{uuid.uuid4().hex[:8].upper()}"
        now = datetime.now().isoformat()

        conn = sqlite3.connect(DATABASE)
        taken = _tree_id_taken(conn.cursor(), (qr_data.get('treeId') or '').strip())
        conn.close()
        if taken:
            return jsonify({'success': False, 'error': f"Tree ID {qr_data.get('treeId')} is already used by another tree"}), 409
        
        saved_images, new_video, failed_files = _save_tree_files(files)
        tree_video_url = new_video or ''
        if isinstance(qr_data.get('images'), list):
            tree_images = _order_tree_images(qr_data['images'], [], saved_images)
        else:
            tree_images = [im for im in saved_images if im]
        
        # ========== FIXED: Store URL in QR code that points to tree viewer page ==========
        # This makes QR code smaller and allows displaying images/videos properly
        tree_scan_url = f"{PUBLIC_BASE_URL}/tree-viewer.html?id={qr_id}"
        
        app.logger.info(f"QR will redirect to: {tree_scan_url}")
        
        # Generate QR with URL (much smaller than full JSON)
        qr = qrcode.QRCode(
            version=None,  # Auto-select up to version 40
            error_correction=qrcode.constants.ERROR_CORRECT_M,  # Medium error correction
            box_size=8,
            border=4,
        )
        qr.add_data(tree_scan_url)
        qr.make(fit=True)
        qr_img = qr.make_image(fill_color="black", back_color="white")
        
        app.logger.info(f"QR generated with version: {qr.version}")
        
        # Save QR code
        clean_name = re.sub(r'[^a-zA-Z0-9]', '', qr_data.get('treeName', 'tree'))[:20]
        qr_filename = f"qr_{qr_id}_{clean_name}_{uuid.uuid4().hex[:4]}.png"
        qr_path = os.path.join(app.config['UPLOAD_FOLDER'], 'qrcodes', qr_filename)
        os.makedirs(os.path.dirname(qr_path), exist_ok=True)
        qr_img.save(qr_path, 'PNG', optimize=True)
        
        # Create styled QR
        styled_qr_filename = f"styled_{qr_filename}"
        styled_qr_path = os.path.join(app.config['UPLOAD_FOLDER'], 'qrcodes', styled_qr_filename)
        
        try:
            qr_img_styled = Image.new('RGB', (qr_img.width + 40, qr_img.height + 60), 'white')
            qr_img_styled.paste(qr_img, (20, 20))
            draw = ImageDraw.Draw(qr_img_styled)
            try:
                font = ImageFont.truetype("arial.ttf", 20)
            except:
                font = ImageFont.load_default()
            tree_name_short = qr_data.get('treeName', 'Tree')[:20]
            draw.text((qr_img_styled.width // 2, qr_img.height + 35), 
                     tree_name_short, fill='black', anchor='mm', font=font)
            qr_img_styled.save(styled_qr_path, 'PNG', optimize=True)
            qr_code_url = f'/uploads/qrcodes/{styled_qr_filename}'
        except:
            qr_code_url = f'/uploads/qrcodes/{qr_filename}'
        
        # Save to database
        tree_images_json = json.dumps(tree_images, ensure_ascii=False) if tree_images else ''
        
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT INTO qr_data 
            (id, tree_id, tree_name, scientific_name, planted_date, location,
             coordinates, planted_by, maintenance_by, tree_age, tree_height,
             description, health_status, last_maintenance, next_maintenance,
             watering_schedule, qr_code_url, tree_image_urls, tree_video_url,
             created_date, updated_date, status, qr_style, tree_age_years,
             tree_age_months, girth_size, canopy_size, soil_type,
             watering_frequency, special_notes, common_name, local_name, family, references_text)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            qr_id,
            qr_data.get('treeId', ''),
            qr_data.get('treeName', ''),
            qr_data.get('scientificName', ''),
            qr_data.get('plantedDate') or datetime.now().isoformat(),
            qr_data.get('location', ''),
            qr_data.get('coordinates', ''),
            qr_data.get('plantedBy', ''),
            qr_data.get('maintenanceBy', ''),
            qr_data.get('treeAge', ''),
            qr_data.get('treeHeight', ''),
            qr_data.get('description', ''),
            qr_data.get('healthStatus', 'Good'),
            qr_data.get('lastMaintenance', ''),
            qr_data.get('nextMaintenance', ''),
            qr_data.get('wateringSchedule', ''),
            qr_code_url,
            tree_images_json,
            tree_video_url,
            now,
            now,
            'Active',
            qr_data.get('qrStyle', 'default'),
            None, None,
            qr_data.get('girthSize', ''),
            qr_data.get('canopySize', ''),
            qr_data.get('soilType', ''),
            qr_data.get('wateringFrequency', ''),
            qr_data.get('specialNotes', ''),
            qr_data.get('commonName', ''),
            qr_data.get('localName', ''),
            qr_data.get('family', ''),
            qr_data.get('referencesText', '')
        ))
        
        conn.commit()
        conn.close()
        
        if admin_info:
            log_activity(
                user_id=admin_info[0],
                action='create',
                entity_type='qr',
                entity_id=qr_id,
                details={'treeName': qr_data.get('treeName')}
            )
        
        app.logger.info(f"QR generated: {qr_id} - {qr_data.get('treeName')}")
        
        return jsonify({
            'success': True,
            'message': 'Tree QR data saved successfully',
            'qrId': qr_id,
            'qrCodeUrl': qr_code_url,
            'treeImages': tree_images,
            'treeVideoUrl': tree_video_url,
            'scanUrl': tree_scan_url,
            'failedFiles': failed_files,
            'timestamp': now
        })
        
    except Exception as e:
        app.logger.error(f"Error generating QR: {e}")
        app.logger.error(traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500
    
@app.route('/api/qr/<qr_id>', methods=['PUT'])
def update_qr(qr_id):
    """Update QR data"""
    try:
        data = request.json
        qr_data = data.get('data', {})
        files = data.get('files', [])
        
        # Get admin info from token
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            return jsonify({'success': False, 'error': 'No token provided'}), 401
            
        admin_info = None
        if token:
            conn = sqlite3.connect(DATABASE)
            cursor = conn.cursor()
            cursor.execute('SELECT user_id FROM sessions WHERE token = ? AND expires_at > ?', (token, time.time()))
            session = cursor.fetchone()
            if session:
                cursor.execute('SELECT id, email FROM admin_users WHERE id = ?', (session[0],))
                admin_info = cursor.fetchone()
            conn.close()
            
        if not admin_info:
            return jsonify({'success': False, 'error': 'Invalid or expired token'}), 401
        
        now = datetime.now().isoformat()
        
        # Get existing QR data
        conn = sqlite3.connect(DATABASE)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM qr_data WHERE id = ?', (qr_id,))
        existing = cursor.fetchone()
        
        if not existing:
            return jsonify({'success': False, 'error': 'QR data not found'}), 404
        
        new_tree_id = (qr_data.get('treeId') or '').strip()
        if new_tree_id and new_tree_id != existing['tree_id'] and _tree_id_taken(cursor, new_tree_id, qr_id):
            conn.close()
            return jsonify({'success': False, 'error': f"Tree ID {new_tree_id} is already used by another tree"}), 409

        tree_video_url = existing['tree_video_url'] if existing else ''
        saved_images, new_video, failed_files = _save_tree_files(files)
        if new_video:
            tree_video_url = new_video
        tree_images = [im for im in saved_images if im]
        
        # Existing photos: if the admin form sends 'keepImages' (list of URLs still shown in the
        # edit preview) keep exactly those, in that order, before the new uploads. Otherwise
        # keep all existing photos when nothing new was uploaded (old behaviour).
        existing_images = []
        if existing and existing['tree_image_urls']:
            try:
                parsed = json.loads(existing['tree_image_urls'])
                if isinstance(parsed, list):
                    existing_images = parsed
            except Exception:
                pass
        keep = qr_data.get('keepImages')
        if isinstance(qr_data.get('images'), list):
            tree_images = _order_tree_images(qr_data['images'], existing_images, saved_images)
        elif isinstance(keep, list):
            by_url = {img.get('url'): img for img in existing_images if isinstance(img, dict)}
            tree_images = [by_url[u] for u in keep if u in by_url] + tree_images
        elif not tree_images:
            tree_images = existing_images
        if qr_data.get('removeVideo'):
            tree_video_url = ''
        
        # Convert tree images to JSON
        tree_images_json = json.dumps(tree_images, ensure_ascii=False) if tree_images else ''
        ex_keys = existing.keys()
        
        cursor.execute('''
            UPDATE qr_data SET
                common_name = ?,
                local_name = ?,
                family = ?,
                references_text = ?,
                tree_id = ?,
                tree_name = ?,
                scientific_name = ?,
                planted_date = ?,
                location = ?,
                coordinates = ?,
                planted_by = ?,
                maintenance_by = ?,
                tree_age = ?,
                tree_height = ?,
                description = ?,
                health_status = ?,
                last_maintenance = ?,
                next_maintenance = ?,
                watering_schedule = ?,
                tree_image_urls = ?,
                tree_video_url = ?,
                updated_date = ?,
                qr_style = ?,
                girth_size = ?,
                canopy_size = ?,
                soil_type = ?,
                watering_frequency = ?,
                special_notes = ?
            WHERE id = ?
        ''', (
            qr_data.get('commonName', existing['common_name'] if 'common_name' in ex_keys else ''),
            qr_data.get('localName', existing['local_name'] if 'local_name' in ex_keys else ''),
            qr_data.get('family', existing['family'] if 'family' in ex_keys else ''),
            qr_data.get('referencesText', existing['references_text'] if 'references_text' in ex_keys else ''),
            qr_data.get('treeId') or existing['tree_id'],
            qr_data.get('treeName', existing['tree_name']),
            qr_data.get('scientificName', existing['scientific_name']),
            qr_data.get('plantedDate', existing['planted_date']),
            qr_data.get('location', existing['location']),
            qr_data.get('coordinates', existing['coordinates']),
            qr_data.get('plantedBy', existing['planted_by']),
            qr_data.get('maintenanceBy', existing['maintenance_by']),
            qr_data.get('treeAge', existing['tree_age']),
            qr_data.get('treeHeight', existing['tree_height']),
            qr_data.get('description', existing['description']),
            qr_data.get('healthStatus', existing['health_status']),
            qr_data.get('lastMaintenance', existing['last_maintenance']),
            qr_data.get('nextMaintenance', existing['next_maintenance']),
            qr_data.get('wateringSchedule', existing['watering_schedule']),
            tree_images_json,
            tree_video_url,
            now,
            qr_data.get('qrStyle', existing['qr_style']),
            qr_data.get('girthSize', existing['girth_size']),
            qr_data.get('canopySize', existing['canopy_size']),
            qr_data.get('soilType', existing['soil_type']),
            qr_data.get('wateringFrequency', existing['watering_frequency']),
            qr_data.get('specialNotes', existing['special_notes']),
            qr_id
        ))
        
        conn.commit()
        conn.close()
        
        # Log activity
        if admin_info:
            log_activity(
                user_id=admin_info[0],
                action='update',
                entity_type='qr',
                entity_id=qr_id,
                details={'treeName': qr_data.get('treeName')}
            )
        
        app.logger.info(f"QR updated: {qr_id}")
        
        return jsonify({
            'success': True,
            'message': 'QR data updated successfully',
            'qrId': qr_id,
            'failedFiles': failed_files,
            'timestamp': now
        })
        
    except Exception as e:
        app.logger.error(f"Error updating QR {qr_id}: {e}")
        app.logger.error(traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/qr/<qr_id>', methods=['DELETE'])
def delete_qr(qr_id):
    """Delete QR data (soft delete)"""
    try:
        # Get admin info from token
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            return jsonify({'success': False, 'error': 'No token provided'}), 401
            
        admin_info = None
        if token:
            conn = sqlite3.connect(DATABASE)
            cursor = conn.cursor()
            cursor.execute('SELECT user_id FROM sessions WHERE token = ? AND expires_at > ?', (token, time.time()))
            session = cursor.fetchone()
            if session:
                cursor.execute('SELECT id, email FROM admin_users WHERE id = ?', (session[0],))
                admin_info = cursor.fetchone()
            conn.close()
            
        if not admin_info:
            return jsonify({'success': False, 'error': 'Invalid or expired token'}), 401
        
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        
        cursor.execute('UPDATE qr_data SET status = "Inactive" WHERE id = ?', (qr_id,))
        conn.commit()
        conn.close()
        
        # Log activity
        if admin_info:
            log_activity(
                user_id=admin_info[0],
                action='delete',
                entity_type='qr',
                entity_id=qr_id
            )
        
        app.logger.info(f"QR deleted: {qr_id}")
        
        return jsonify({
            'success': True,
            'message': 'QR data deleted successfully',
            'qrId': qr_id
        })
        
    except Exception as e:
        app.logger.error(f"Error deleting QR {qr_id}: {e}")
        app.logger.error(traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/qr/<qr_id>/code.svg', methods=['GET'])
@app.route('/api/qr/<qr_id>/code.png', methods=['GET'])
def qr_code_image(qr_id):
    """Plain black-on-white QR code for a tree, encoding exactly the address printed on the
    existing tags: {PUBLIC_BASE_URL}/tree-viewer.html?id=<id>. Used by the QR identification card."""
    conn = sqlite3.connect(DATABASE)
    row = conn.execute("SELECT id FROM qr_data WHERE id = ? AND status = 'Active'", (qr_id,)).fetchone()
    conn.close()
    if not row:
        return jsonify({'error': 'Tree not found'}), 404
    url = f"{PUBLIC_BASE_URL}/tree-viewer.html?id={qr_id}"
    qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=20, border=4)
    qr.add_data(url)
    qr.make(fit=True)
    if request.path.endswith('.svg'):
        img = qr.make_image(image_factory=qrcode_svg.SvgPathFillImage)
        buf = BytesIO()
        img.save(buf)
        svg = buf.getvalue().decode('utf-8')
        return app.response_class(svg, mimetype='image/svg+xml')
    img = qr.make_image(fill_color='black', back_color='white')
    buf = BytesIO()
    img.save(buf, 'PNG')
    return app.response_class(buf.getvalue(), mimetype='image/png')

@app.route('/api/qr/scan/<qr_id>', methods=['POST'])
def increment_qr_scan(qr_id):
    """Increment QR scan count"""
    try:
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        
        cursor.execute('''
            UPDATE qr_data SET qr_scan_count = qr_scan_count + 1 WHERE id = ?
        ''', (qr_id,))
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'Scan count incremented',
            'qrId': qr_id
        })
        
    except Exception as e:
        app.logger.error(f"Error incrementing scan count for {qr_id}: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/qr/download/<qr_id>', methods=['POST'])
def increment_qr_download(qr_id):
    """Increment QR download count"""
    try:
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        
        cursor.execute('''
            UPDATE qr_data SET qr_download_count = qr_download_count + 1 WHERE id = ?
        ''', (qr_id,))
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'Download count incremented'
        })
        
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/qr/print/<qr_id>', methods=['POST'])
def increment_qr_print(qr_id):
    """Increment QR print count"""
    try:
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        
        cursor.execute('''
            UPDATE qr_data SET qr_print_count = qr_print_count + 1 WHERE id = ?
        ''', (qr_id,))
        
        conn.commit()
        conn.close()
        
        return jsonify({
            'success': True,
            'message': 'Print count incremented'
        })
        
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

# ============ PROFILE ENDPOINTS ============
@app.route('/api/profile', methods=['GET'])
def get_profile():
    """Get profile configuration"""
    try:
        conn = sqlite3.connect(DATABASE)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM profile_config WHERE key = "profile-image"')
        row = cursor.fetchone()
        conn.close()
        
        if row:
            # Check if the file still exists
            file_path = row['value'].replace('/uploads/', '')
            full_path = os.path.join(app.config['UPLOAD_FOLDER'], file_path)
            
            if os.path.exists(full_path):
                # Get file info
                file_stat = os.stat(full_path)
                
                return jsonify({
                    'profileImage': row['value'],
                    'thumbnailUrl': row['thumbnail'] or row['value'],
                    'updatedAt': row['updated_at'],
                    'updatedDisplay': format_date(row['updated_at']),
                    'metadata': json.loads(row['metadata']) if row['metadata'] else {},
                    'version': row['version'],
                    'createdAt': row['created_at'],
                    'fileSize': file_stat.st_size,
                    'fileExists': True
                })
            else:
                # File doesn't exist, return default
                return jsonify({
                    'profileImage': '/uploads/profile/default-profile.jpg',
                    'thumbnailUrl': '/uploads/profile/default-profile.jpg',
                    'updatedAt': None,
                    'updatedDisplay': 'Never',
                    'metadata': {'name': 'Default Profile', 'type': 'default'},
                    'fileExists': False
                })
        else:
            return jsonify({
                'profileImage': '/uploads/profile/default-profile.jpg',
                'thumbnailUrl': '/uploads/profile/default-profile.jpg',
                'updatedAt': None,
                'updatedDisplay': 'Never',
                'metadata': {'name': 'Default Profile', 'type': 'default'}
            })
            
    except Exception as e:
        app.logger.error(f"Error getting profile: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/profile', methods=['POST'])
def update_profile():
    """Update profile image"""
    try:
        data = request.json
        image_data = data.get('imageData', '')
        filename = data.get('fileName', 'profile.jpg')
        metadata = data.get('metadata', {})
        
        # Get admin info from token
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            return jsonify({'success': False, 'error': 'No token provided'}), 401
            
        admin_info = None
        if token:
            conn = sqlite3.connect(DATABASE)
            cursor = conn.cursor()
            cursor.execute('SELECT user_id FROM sessions WHERE token = ? AND expires_at > ?', (token, time.time()))
            session = cursor.fetchone()
            if session:
                cursor.execute('SELECT id, email FROM admin_users WHERE id = ?', (session[0],))
                admin_info = cursor.fetchone()
            conn.close()
            
        if not admin_info:
            return jsonify({'success': False, 'error': 'Invalid or expired token'}), 401
        
        # Save file with profile subfolder to keep it separate
        saved_file = save_base64_file(image_data, filename, subfolder='profile')
        
        if saved_file and saved_file.get('url'):
            now = datetime.now().isoformat()
            
            conn = sqlite3.connect(DATABASE)
            cursor = conn.cursor()
            
            # Delete old profile image file if it exists and is not default
            cursor.execute('SELECT * FROM profile_config WHERE key = "profile-image"')
            old_profile = cursor.fetchone()
            if old_profile:
                old_path = old_profile[1].replace('/uploads/', '')
                if old_path and 'default-profile' not in old_path:
                    full_old_path = os.path.join(app.config['UPLOAD_FOLDER'], old_path)
                    if os.path.exists(full_old_path):
                        try:
                            os.remove(full_old_path)
                            app.logger.info(f"Deleted old profile image: {full_old_path}")
                        except Exception as e:
                            app.logger.error(f"Error deleting old profile: {e}")
            
            # Get current version
            version = 1
            if old_profile and old_profile[4]:  # metadata column
                try:
                    old_metadata = json.loads(old_profile[4])
                    version = old_metadata.get('version', 0) + 1
                except:
                    version = old_profile[5] + 1 if old_profile[5] else 2  # version column
            
            cursor.execute('''
                INSERT OR REPLACE INTO profile_config (key, value, thumbnail, updated_at, metadata, created_at, version)
                VALUES (?, ?, ?, ?, ?, COALESCE((SELECT created_at FROM profile_config WHERE key = "profile-image"), ?), ?)
            ''', (
                'profile-image',
                saved_file['url'],
                saved_file.get('thumbnail', saved_file['url']),
                now,
                json.dumps({**metadata, 'filename': filename, 'version': version}),
                now,
                version
            ))
            
            conn.commit()
            conn.close()
            
            # Log activity
            if admin_info:
                log_activity(
                    user_id=admin_info[0],
                    action='update',
                    entity_type='profile',
                    entity_id='profile-image',
                    details={'version': version}
                )
            
            app.logger.info(f"Profile image updated (v{version})")
            
            return jsonify({
                'success': True,
                'profileImage': saved_file['url'],
                'thumbnailUrl': saved_file.get('thumbnail', saved_file['url']),
                'message': 'Profile image updated successfully',
                'timestamp': now,
                'displayDate': format_date(now),
                'version': version
            })
        else:
            return jsonify({'success': False, 'error': 'Failed to save file'}), 500
            
    except Exception as e:
        app.logger.error(f"Error updating profile: {e}")
        app.logger.error(traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

# ============ STATISTICS ENDPOINT ============
@app.route('/api/stats', methods=['GET'])
def get_stats():
    """Get website statistics"""
    try:
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        
        cursor.execute("SELECT COUNT(*) FROM content WHERE type = 'case' AND status = 'Active'")
        cases = cursor.fetchone()[0]
        
        cursor.execute("SELECT COUNT(*) FROM content WHERE type = 'post' AND status = 'Active'")
        posts = cursor.fetchone()[0]
        
        cursor.execute("SELECT COUNT(*) FROM content WHERE type = 'blog' AND status = 'Active'")
        blogs = cursor.fetchone()[0]
        
        cursor.execute("SELECT COUNT(*) FROM content WHERE type = 'announcement' AND status = 'Active'")
        announcements = cursor.fetchone()[0]
        
        cursor.execute("SELECT COUNT(*) FROM newspapers WHERE status = 'Active'")
        newspapers = cursor.fetchone()[0]
        
        cursor.execute("SELECT COUNT(*) FROM qr_data WHERE status = 'Active'")
        qr_codes = cursor.fetchone()[0]
        
        # Get total views
        cursor.execute("SELECT SUM(views) FROM content WHERE status = 'Active'")
        total_views = cursor.fetchone()[0] or 0
        
        # Get total QR scans
        cursor.execute("SELECT SUM(qr_scan_count) FROM qr_data WHERE status = 'Active'")
        total_qr_scans = cursor.fetchone()[0] or 0
        
        # Get total downloads
        cursor.execute("SELECT SUM(qr_download_count) FROM qr_data WHERE status = 'Active'")
        total_downloads = cursor.fetchone()[0] or 0
        
        # Get total prints
        cursor.execute("SELECT SUM(qr_print_count) FROM qr_data WHERE status = 'Active'")
        total_prints = cursor.fetchone()[0] or 0
        
        # Get pending appointments
        cursor.execute("SELECT COUNT(*) FROM appointments WHERE status = 'Pending'")
        pending_appointments = cursor.fetchone()[0] or 0
        
        # Get pending requests
        cursor.execute("SELECT COUNT(*) FROM requests WHERE status = 'Pending'")
        pending_requests = cursor.fetchone()[0] or 0
        
        # Get content by category
        cursor.execute("SELECT category, COUNT(*) FROM content WHERE status = 'Active' GROUP BY category")
        categories = cursor.fetchall()
        
        # Get QR by health status
        cursor.execute("SELECT health_status, COUNT(*) FROM qr_data WHERE status = 'Active' GROUP BY health_status")
        health_stats = cursor.fetchall()
        
        conn.close()
        
        return jsonify({
            'cases': cases,
            'posts': posts,
            'blogs': blogs,
            'announcements': announcements,
            'newspapers': newspapers,
            'qr': qr_codes,
            'totalContent': cases + posts + blogs + announcements,
            'totalViews': total_views,
            'totalQrScans': total_qr_scans,
            'totalDownloads': total_downloads,
            'totalPrints': total_prints,
            'pendingAppointments': pending_appointments,
            'pendingRequests': pending_requests,
            'categories': [{'category': cat[0], 'count': cat[1]} for cat in categories if cat[0]],
            'healthStats': [{'status': stat[0], 'count': stat[1]} for stat in health_stats],
            'updated': datetime.now().isoformat(),
            'displayUpdated': format_date(datetime.now().isoformat())
        })
        
    except Exception as e:
        app.logger.error(f"Error getting stats: {e}")
        return jsonify({'error': str(e)}), 500

# ============ SETTINGS ENDPOINTS ============
@app.route('/api/settings', methods=['GET'])
def get_settings():
    """Get website settings"""
    try:
        conn = sqlite3.connect(DATABASE)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM settings')
        rows = cursor.fetchall()
        
        settings = {}
        for row in rows:
            try:
                raw = row['value'] or ''
                value = json.loads(raw) if raw.startswith('{') or raw.startswith('[') else raw
            except:
                value = row['value']
            
            settings[row['key']] = {
                'value': value,
                'updated_at': row['updated_at'],
                'display_updated': format_date(row['updated_at']),
                'description': row['description'],
                'type': row['type'],
                'group': row['group_name']
            }
        
        conn.close()
        
        return jsonify(settings)
        
    except Exception as e:
        app.logger.error(f"Error getting settings: {e}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/settings', methods=['POST'])
def update_settings():
    """Update website settings"""
    try:
        data = request.json
        key = data.get('key')
        value = data.get('value')
        
        # Get admin info from token
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            return jsonify({'success': False, 'error': 'No token provided'}), 401
            
        admin_info = None
        if token:
            conn = sqlite3.connect(DATABASE)
            cursor = conn.cursor()
            cursor.execute('SELECT user_id FROM sessions WHERE token = ? AND expires_at > ?', (token, time.time()))
            session = cursor.fetchone()
            if session:
                cursor.execute('SELECT id, email FROM admin_users WHERE id = ?', (session[0],))
                admin_info = cursor.fetchone()
            conn.close()
            
        if not admin_info:
            return jsonify({'success': False, 'error': 'Invalid or expired token'}), 401
        
        if not key:
            return jsonify({'success': False, 'error': 'Key is required'}), 400
        
        now = datetime.now().isoformat()
        
        # Convert value to JSON string if it's a dict or list
        if isinstance(value, (dict, list)):
            value_json = json.dumps(value)
        else:
            value_json = str(value)
        
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        
        # Check if key exists
        cursor.execute("SELECT * FROM settings WHERE key = ?", (key,))
        existing = cursor.fetchone()
        
        if existing:
            cursor.execute('''
                UPDATE settings SET value = ?, updated_at = ? WHERE key = ?
            ''', (value_json, now, key))
        else:
            cursor.execute('''
                INSERT INTO settings (key, value, updated_at, description, type, group_name)
                VALUES (?, ?, ?, ?, ?, ?)
            ''', (key, value_json, now, '', 'string', 'general'))
        
        conn.commit()
        conn.close()
        
        # Log activity
        if admin_info:
            log_activity(
                user_id=admin_info[0],
                action='update',
                entity_type='settings',
                entity_id=key,
                details={'key': key}
            )
        
        app.logger.info(f"Settings updated: {key}")
        
        return jsonify({
            'success': True,
            'message': 'Settings updated successfully',
            'key': key,
            'timestamp': now,
            'displayDate': format_date(now)
        })
        
    except Exception as e:
        app.logger.error(f"Error updating settings: {e}")
        app.logger.error(traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

# ============ ACTIVITY LOG ENDPOINTS ============
@app.route('/api/activity', methods=['GET'])
def get_activity():
    """Get activity log"""
    try:
        # Check admin auth
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            return jsonify({'error': 'Unauthorized'}), 401
        
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        cursor.execute('SELECT user_id FROM sessions WHERE token = ? AND expires_at > ?', (token, time.time()))
        session = cursor.fetchone()
        
        if not session:
            return jsonify({'error': 'Invalid token'}), 401
        
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        limit = request.args.get('limit', 50)
        
        cursor.execute('''
            SELECT a.*, u.name, u.email 
            FROM activity_log a
            LEFT JOIN admin_users u ON a.user_id = u.id
            ORDER BY a.created_at DESC
            LIMIT ?
        ''', (limit,))
        
        rows = cursor.fetchall()
        activities = []
        
        for row in rows:
            item = dict(row)
            item['displayDate'] = format_date(item['created_at'])
            if item['details']:
                try:
                    item['details'] = json.loads(item['details'])
                except:
                    pass
            activities.append(item)
        
        conn.close()
        
        return jsonify(activities)
        
    except Exception as e:
        app.logger.error(f"Error getting activity: {e}")
        return jsonify({'error': str(e)}), 500

# ============ PING ENDPOINT ============
@app.route('/api/ping', methods=['GET'])
def ping():
    """Health check endpoint"""
    return jsonify({
        'status': 'OK',
        'message': 'KC Jain Advocate Website API',
        'version': '4.5.0-python',
        'timestamp': datetime.now().isoformat(),
        'displayDate': format_date(datetime.now().isoformat()),
        'timezone': 'Asia/Kolkata',
        'database': DATABASE,
        'uploadFolder': UPLOAD_FOLDER,
        'maxFileSize': f"{MAX_CONTENT_LENGTH // (1024*1024)}MB",
        'maxImageSize': f"{MAX_IMAGE_SIZE // (1024*1024)}MB",
        'maxVideoSize': f"{MAX_VIDEO_SIZE // (1024*1024)}MB",
        'features': [
            'File Upload',
            'QR Generation',
            'Statistics',
            'Profile Management',
            'SQLite Database',
            'Multiple Image Support',
            'Admin Authentication',
            'Settings Management',
            'Thumbnail Generation',
            'Scan Tracking',
            'Download Tracking',
            'Print Tracking',
            'Persistent Profile Image',
            'Activity Logging',
            'Session Management',
            'Image Optimization',
            'Styled QR Codes',
            'Category Filtering',
            'Health Status Tracking',
            'Pagination Support',
            'Newspaper Management',
            'Book/Resource Management',
            'Appointment Management',
            'Request Management'
        ]
    })

# ============ AI PHOTO CHECK ============
def _session_user(token):
    conn = sqlite3.connect(DATABASE)
    row = conn.execute('SELECT user_id FROM sessions WHERE token = ? AND expires_at > ?', (token, time.time())).fetchone()
    conn.close()
    return row[0] if row else None

def _face_refs():
    conn = sqlite3.connect(DATABASE)
    rows = conn.execute('SELECT embedding FROM face_refs').fetchall()
    conn.close()
    return [json.loads(r[0]) for r in rows]

def _add_face_ref(image_bytes, source):
    emb, msg = ai_photo.face_embedding_from_bytes(image_bytes)
    if emb is None:
        return False, msg
    conn = sqlite3.connect(DATABASE)
    conn.execute('INSERT INTO face_refs (embedding, source, created_at) VALUES (?, ?, ?)',
                 (json.dumps([round(v, 6) for v in emb]), source, datetime.now().isoformat()))
    conn.commit()
    conn.close()
    return True, 'ok'

def _b64_bytes(data):
    if ',' in data:
        data = data.split(',', 1)[1]
    return base64.b64decode(data)

@app.route('/api/photo/check', methods=['POST'])
def photo_check():
    """AI check + enhanced draft. Body: {kind: profile|press|content, imageData}. Nothing is saved."""
    if not _session_user(request.headers.get('Authorization', '').replace('Bearer ', '')):
        return jsonify({'success': False, 'error': 'Invalid or expired token'}), 401
    if not AI_PHOTO:
        return jsonify({'success': True, 'available': False})
    data = request.json or {}
    kind = data.get('kind') if data.get('kind') in ('profile', 'press', 'content') else 'content'
    try:
        raw = _b64_bytes(data.get('imageData', ''))
        if len(raw) > MAX_IMAGE_SIZE:
            return jsonify({'success': False, 'error': 'Image is larger than 10 MB'}), 400
        result = ai_photo.analyze(kind, raw, _face_refs() if kind == 'profile' else None)
        result.update({'success': True, 'available': True, 'references': len(_face_refs())})
        return jsonify(result)
    except Exception as e:
        app.logger.error(f"Photo check error: {e}")
        return jsonify({'success': False, 'error': 'Could not analyse this image'}), 500

@app.route('/api/photo/references', methods=['GET', 'POST', 'DELETE'])
def photo_references():
    """GET: how many reference photos. POST {imageData}: add one. DELETE: remove all."""
    if not _session_user(request.headers.get('Authorization', '').replace('Bearer ', '')):
        return jsonify({'success': False, 'error': 'Invalid or expired token'}), 401
    if request.method == 'GET':
        return jsonify({'success': True, 'available': AI_PHOTO, 'count': len(_face_refs())})
    if request.method == 'DELETE':
        conn = sqlite3.connect(DATABASE)
        conn.execute('DELETE FROM face_refs')
        conn.commit()
        conn.close()
        app.logger.info("Face reference photos cleared")
        return jsonify({'success': True, 'count': 0})
    if not AI_PHOTO:
        return jsonify({'success': False, 'error': 'AI photo check is not installed on the server'}), 400
    ok, msg = _add_face_ref(_b64_bytes((request.json or {}).get('imageData', '')), 'manual')
    if not ok:
        return jsonify({'success': False, 'error': msg}), 400
    app.logger.info("Face reference photo added")
    return jsonify({'success': True, 'count': len(_face_refs())})

# ============ SITE IMAGES (e.g. home page background wallpaper) ============
SITE_IMAGE_KEYS = {'hero_background'}

@app.route('/api/site-image', methods=['POST'])
def upload_site_image():
    """Upload or remove a site-wide image. Body: {key, imageData} or {key, remove: true}"""
    try:
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        cursor.execute('SELECT user_id FROM sessions WHERE token = ? AND expires_at > ?', (token, time.time()))
        if not cursor.fetchone():
            conn.close()
            return jsonify({'success': False, 'error': 'Invalid or expired token'}), 401
        data = request.json or {}
        key = data.get('key')
        if key not in SITE_IMAGE_KEYS:
            conn.close()
            return jsonify({'success': False, 'error': 'Unknown image key'}), 400
        url = ''
        if not data.get('remove'):
            saved = save_base64_file(data.get('imageData', ''), f'{key}.jpg', subfolder='site')
            if not saved or saved.get('type') != 'image':
                conn.close()
                return jsonify({'success': False, 'error': 'Not a valid image (max 10MB)'}), 400
            url = saved['url']
        now = datetime.now().isoformat()
        cursor.execute("SELECT key FROM settings WHERE key = ?", (key,))
        if cursor.fetchone():
            cursor.execute("UPDATE settings SET value = ?, updated_at = ? WHERE key = ?", (url, now, key))
        else:
            cursor.execute("INSERT INTO settings (key, value, updated_at, description, type, group_name) VALUES (?, ?, ?, ?, ?, ?)",
                           (key, url, now, 'Home page background image', 'image', 'appearance'))
        conn.commit()
        conn.close()
        app.logger.info(f"Site image {'removed' if not url else 'updated'}: {key}")
        return jsonify({'success': True, 'key': key, 'url': url})
    except Exception as e:
        app.logger.error(f"Site image error: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

# ============ PROFILE IMAGE UPLOAD ENDPOINT ============
@app.route('/api/profile/upload', methods=['POST'])
def upload_profile_image():
    """Upload profile image"""
    try:
        # Get admin info from token
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            return jsonify({'success': False, 'error': 'No token provided'}), 401
            
        conn = sqlite3.connect(DATABASE)
        cursor = conn.cursor()
        cursor.execute('SELECT user_id FROM sessions WHERE token = ? AND expires_at > ?', 
                      (token, time.time()))
        session = cursor.fetchone()
        
        if not session:
            conn.close()
            return jsonify({'success': False, 'error': 'Invalid or expired token'}), 401
        
        # Get the image data from request
        data = request.json
        image_data = data.get('imageData', '')
        
        if not image_data:
            return jsonify({'success': False, 'error': 'No image data provided'}), 400
        
        # Process the image
        if ',' in image_data:
            image_data = image_data.split(',')[1]
        
        # Decode image
        image_bytes = base64.b64decode(image_data)

        # AI check: refuse photos that fail (no face, blurry, or not KC Jain) even if the page is bypassed
        first_reference = False
        if AI_PHOTO:
            refs = _face_refs()
            report = ai_photo.analyze('profile', image_bytes, refs)
            if report['verdict'] == 'fail':
                conn.close()
                reasons = '; '.join(c['detail'] for c in report['checks'] if c['status'] == 'fail')
                return jsonify({'success': False, 'error': 'Photo not accepted: ' + reasons}), 422
            first_reference = not refs
        
        # Generate unique filename
        filename = f"profile_{uuid.uuid4().hex}.jpg"
        file_path = os.path.join(app.config['UPLOAD_FOLDER'], 'profile', filename)
        
        # Save image
        with open(file_path, 'wb') as f:
            f.write(image_bytes)
        
        # Optimize image
        try:
            img = Image.open(file_path)
            # Resize if too large
            if max(img.size) > 800:
                img.thumbnail((800, 800), Image.Resampling.LANCZOS)
            # Convert to RGB if necessary
            if img.mode in ('RGBA', 'LA', 'P'):
                rgb_img = Image.new('RGB', img.size, (255, 255, 255))
                rgb_img.paste(img, mask=img.split()[-1] if img.mode == 'RGBA' else None)
                img = rgb_img
            img.save(file_path, optimize=True, quality=85)
        except Exception as e:
            app.logger.error(f"Error optimizing image: {e}")
        
        # Create thumbnail
        thumbnail_filename = f"thumb_{filename}"
        thumbnail_path = os.path.join(app.config['UPLOAD_FOLDER'], 'profile', thumbnail_filename)
        try:
            img = Image.open(file_path)
            img.thumbnail((300, 300), Image.Resampling.LANCZOS)
            img.save(thumbnail_path, optimize=True, quality=85)
        except Exception as e:
            app.logger.error(f"Error creating thumbnail: {e}")
            thumbnail_path = file_path
            thumbnail_filename = filename
        
        # Update database
        profile_url = f'/uploads/profile/{filename}'
        thumbnail_url = f'/uploads/profile/{thumbnail_filename}'
        
        # Check if profile config exists
        cursor.execute("SELECT * FROM profile_config WHERE key = 'profile-image'")
        existing = cursor.fetchone()
        
        if existing:
            # Delete old image files if they exist
            try:
                old_value = existing[1]  # value column
                if old_value and '/uploads/profile/' in old_value:
                    old_filename = old_value.replace('/uploads/profile/', '')
                    old_path = os.path.join(app.config['UPLOAD_FOLDER'], 'profile', old_filename)
                    if os.path.exists(old_path) and 'default-profile' not in old_path:
                        os.remove(old_path)
                    
                    # Also delete old thumbnail
                    old_thumb = existing[2]  # thumbnail column
                    if old_thumb and '/uploads/profile/' in old_thumb:
                        old_thumb_filename = old_thumb.replace('/uploads/profile/', '')
                        old_thumb_path = os.path.join(app.config['UPLOAD_FOLDER'], 'profile', old_thumb_filename)
                        if os.path.exists(old_thumb_path) and 'default-profile' not in old_thumb_path:
                            os.remove(old_thumb_path)
            except Exception as e:
                app.logger.error(f"Error deleting old profile: {e}")
            
            # Update existing record
            cursor.execute('''
                UPDATE profile_config 
                SET value = ?, thumbnail = ?, updated_at = ?
                WHERE key = 'profile-image'
            ''', (profile_url, thumbnail_url, datetime.now().isoformat()))
        else:
            # Insert new record
            cursor.execute('''
                INSERT INTO profile_config (key, value, thumbnail, updated_at)
                VALUES (?, ?, ?, ?)
            ''', ('profile-image', profile_url, thumbnail_url, datetime.now().isoformat()))
        
        conn.commit()
        conn.close()

        # The first approved photo becomes the reference for future face checks
        if AI_PHOTO and first_reference:
            _add_face_ref(image_bytes, 'first approved profile photo')
        
        return jsonify({
            'success': True,
            'message': 'Profile image uploaded successfully',
            'profileImage': profile_url,
            'thumbnailUrl': thumbnail_url
        })
        
    except Exception as e:
        app.logger.error(f"Error uploading profile image: {e}")
        app.logger.error(traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500
    

@app.after_request
def no_cache_for_api(response):
    """Always serve fresh data from the API, so a QR scan shows the latest edit immediately."""
    if request.path.startswith('/api/'):
        response.headers['Cache-Control'] = 'no-store'
    return response

# ============ ERROR HANDLERS ============
@app.errorhandler(404)
def not_found_error(error):
    app.logger.warning(f"404 error: {request.path}")
    return jsonify({'error': 'Not found', 'status': 404, 'path': request.path}), 404

@app.errorhandler(500)
def internal_error(error):
    app.logger.error(f"500 error: {error}")
    return jsonify({'error': 'Internal server error', 'status': 500}), 500

@app.errorhandler(413)
def too_large_error(error):
    app.logger.warning(f"413 error: File too large")
    return jsonify({'error': 'File too large', 'status': 413}), 413

# ============ MAIN ============
if __name__ == '__main__':
    print("=" * 70)
    print(" KC Jain Advocate Website - Python Backend v4.5 (QR Fixed)")
    print("=" * 70)
    print(f" Database: {DATABASE}")
    print(f" Upload folder: {UPLOAD_FOLDER}")
    print(f" Max file size: {MAX_CONTENT_LENGTH // (1024*1024)}MB")
    print(f" Max image size: {MAX_IMAGE_SIZE // (1024*1024)}MB")
    print(f" Max video size: {MAX_VIDEO_SIZE // (1024*1024)}MB")
    print("=" * 70)
    print(" Features:")
    print("  ✓ Content Management (Cases, Posts, Blogs, Announcements)")
    print("  ✓ QR Code Generation for Trees (FIXED: auto version selection)")
    print("  ✓ Newspaper Cuttings Management")
    print("  ✓ Books & Resources Management")
    print("  ✓ Appointment Request Management")
    print("  ✓ General Inquiry Management")
    print("  ✓ Profile Image Management")
    print("  ✓ Admin Authentication")
    print("  ✓ File Upload (Images, Videos, Documents)")
    print("  ✓ Statistics Tracking")
    print("  ✓ Activity Logging")
    print("  ✓ Settings Management")
    print("=" * 70)
    print(" Log in with an admin account. Change the default password from the admin panel.")
    print("=" * 70)
    print(" Starting server at http://localhost:5000")
    print(" Press Ctrl+C to stop")
    print("=" * 70)
    
    # Run the app
    app.run(
        host='0.0.0.0',
        port=5000,
        # The Werkzeug debugger lets anyone on the network run code on this computer, so it is
        # off unless FLASK_DEBUG=1 is set in .env
        debug=os.environ.get('FLASK_DEBUG') == '1',
        threaded=True
    )