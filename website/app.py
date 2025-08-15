from flask import Flask, render_template, request, jsonify
from flask_socketio import SocketIO
import os
import requests
from dotenv import load_dotenv
import json

load_dotenv()

app = Flask(__name__, template_folder='templates', static_folder='static')
app.config['SECRET_KEY'] = os.getenv("SECRET_KEY", "a_very_secret_key")
socketio = SocketIO(app)

API_TOKEN = os.getenv("API_TOKEN")
CACHE_FILE = os.path.join(os.path.dirname(__file__), 'website_cache.json')

def load_stats_from_cache():
    """تحميل آخر حالة للوحة التحكم من ملف الكاش."""
    if os.path.exists(CACHE_FILE):
        with open(CACHE_FILE, 'r', encoding='utf-8') as f:
            try:
                return json.load(f)
            except json.JSONDecodeError:
                return {}
    return {}

def save_stats_to_cache(stats):
    """حفظ حالة لوحة التحكم في ملف الكاش."""
    with open(CACHE_FILE, 'w', encoding='utf-8') as f:
        json.dump(stats, f, indent=4)

stats_storage = load_stats_from_cache()

@app.route('/')
def index():
    return render_template('index.html', stats=stats_storage, api_token=API_TOKEN)

@app.route('/update_stats', methods=['POST'])
def update_stats():
    token = request.headers.get('Authorization')
    if not token or token != f'Bearer {API_TOKEN}':
        return jsonify({'error': 'Unauthorized'}), 401
    
    data = request.get_json()
    if not data or 'guild_id' not in data:
        return jsonify({'error': 'Invalid data'}), 400

    guild_id = data['guild_id']
    # Merge new data with existing data instead of replacing it.
    if guild_id in stats_storage:
        stats_storage[guild_id].update(data)
    else:
        stats_storage[guild_id] = data
        
    save_stats_to_cache(stats_storage)
    # إرسال التحديث إلى جميع العملاء المتصلين
    socketio.emit('stats_update', data)
    return jsonify({'success': True})

@app.route('/get_stats')
def get_stats():
    return jsonify(stats_storage)

@app.route('/ban', methods=['POST'])
def ban_member():
    token = request.headers.get('Authorization')
    if not token or token != f'Bearer {API_TOKEN}':
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json()
    if not data or 'guild_id' not in data or 'member_id' not in data:
        return jsonify({'error': 'Invalid data'}), 400

    # Forward the ban request to the bot
    bot_response = requests.post(
        'http://127.0.0.1:8081/ban',
        json=data,
        headers={'Authorization': f'Bearer {API_TOKEN}'}
    )

    return jsonify(bot_response.json()), bot_response.status_code

@app.route('/kick', methods=['POST'])
def kick_member():
    token = request.headers.get('Authorization')
    if not token or token != f'Bearer {API_TOKEN}':
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json()
    if not data or 'guild_id' not in data or 'member_id' not in data:
        return jsonify({'error': 'Invalid data'}), 400

    # Forward the kick request to the bot
    bot_response = requests.post(
        'http://127.0.0.1:8081/kick',
        json=data,
        headers={'Authorization': f'Bearer {API_TOKEN}'}
    )

    return jsonify(bot_response.json()), bot_response.status_code

@app.route('/timeout', methods=['POST'])
def timeout_member():
    token = request.headers.get('Authorization')
    if not token or token != f'Bearer {API_TOKEN}':
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json()
    if not data or 'guild_id' not in data or 'member_id' not in data or 'duration' not in data:
        return jsonify({'error': 'Invalid data'}), 400

    # Forward the timeout request to the bot
    bot_response = requests.post(
        'http://127.0.0.1:8081/timeout',
        json=data,
        headers={'Authorization': f'Bearer {API_TOKEN}'}
    )

    return jsonify(bot_response.json()), bot_response.status_code

@app.route('/member/<int:guild_id>/<int:member_id>')
def get_member_details_route(guild_id, member_id):
    # Forward the member details request to the bot
    bot_response = requests.get(
        f'http://127.0.0.1:8081/member/{guild_id}/{member_id}',
        headers={'Authorization': f'Bearer {API_TOKEN}'}
    )

    return jsonify(bot_response.json()), bot_response.status_code

@app.route('/announcement', methods=['POST'])
def send_announcement_route():
    token = request.headers.get('Authorization')
    if not token or token != f'Bearer {API_TOKEN}':
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json()
    if not data or 'guild_id' not in data or 'channel_id' not in data or 'message' not in data:
        return jsonify({'error': 'Invalid data'}), 400

    # Forward the announcement request to the bot
    bot_response = requests.post(
        'http://127.0.0.1:8081/announcement',
        json=data,
        headers={'Authorization': f'Bearer {API_TOKEN}'}
    )

    return jsonify(bot_response.json()), bot_response.status_code

@app.route('/roles', methods=['POST'])
def manage_roles_route():
    token = request.headers.get('Authorization')
    if not token or token != f'Bearer {API_TOKEN}':
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json()
    if not data or 'guild_id' not in data or 'member_id' not in data or 'roles' not in data:
        return jsonify({'error': 'Invalid data'}), 400

    # Forward the role management request to the bot
    bot_response = requests.post(
        'http://127.0.0.1:8081/roles',
        json=data,
        headers={'Authorization': f'Bearer {API_TOKEN}'}
    )

    return jsonify(bot_response.json()), bot_response.status_code

@app.route('/automod/settings/<guild_id>', methods=['GET'])
def get_automod_settings_route(guild_id):
    """Forward request to get automod settings from the bot."""
    bot_response = requests.get(
        f'http://127.0.0.1:8081/automod/settings/{guild_id}',
        headers={'Authorization': f'Bearer {API_TOKEN}'}
    )
    return jsonify(bot_response.json()), bot_response.status_code

@app.route('/automod/settings', methods=['POST'])
def update_automod_settings_route():
    """Forward request to update automod settings on the bot."""
    token = request.headers.get('Authorization')
    if not token or token != f'Bearer {API_TOKEN}':
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json()
    if not data or 'guild_id' not in data:
        return jsonify({'error': 'Invalid data'}), 400

    bot_response = requests.post(
        'http://127.0.0.1:8081/automod/settings',
        json=data,
        headers={'Authorization': f'Bearer {API_TOKEN}'}
    )

    return jsonify(bot_response.json()), bot_response.status_code

@app.route('/banned/<int:guild_id>', methods=['GET'])
def get_banned_users_route(guild_id):
    bot_response = requests.get(
        f'http://127.0.0.1:8081/banned/{guild_id}',
        headers={'Authorization': f'Bearer {API_TOKEN}'}
    )
    return jsonify(bot_response.json()), bot_response.status_code

@app.route('/unban', methods=['POST'])
def unban_member_route():
    token = request.headers.get('Authorization')
    if not token or token != f'Bearer {API_TOKEN}':
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json()
    if not data or 'guild_id' not in data or 'member_id' not in data:
        return jsonify({'error': 'Invalid data'}), 400

    bot_response = requests.post(
        'http://127.0.0.1:8081/unban',
        json=data,
        headers={'Authorization': f'Bearer {API_TOKEN}'}
    )

    return jsonify(bot_response.json()), bot_response.status_code

@app.route('/role', methods=['POST'])
def create_role_route():
    token = request.headers.get('Authorization')
    if not token or token != f'Bearer {API_TOKEN}':
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json()
    if not data or 'guild_id' not in data or 'role_name' not in data:
        return jsonify({'error': 'Invalid data'}), 400

    bot_response = requests.post(
        'http://127.0.0.1:8081/role',
        json=data,
        headers={'Authorization': f'Bearer {API_TOKEN}'}
    )

    return jsonify(bot_response.json()), bot_response.status_code

@app.route('/role', methods=['DELETE'])
def delete_role_route():
    token = request.headers.get('Authorization')
    if not token or token != f'Bearer {API_TOKEN}':
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json()
    if not data or 'guild_id' not in data or 'role_id' not in data:
        return jsonify({'error': 'Invalid data'}), 400

    bot_response = requests.delete(
        'http://127.0.0.1:8081/role',
        json=data,
        headers={'Authorization': f'Bearer {API_TOKEN}'}
    )

    return jsonify(bot_response.json()), bot_response.status_code

@app.route('/roles/reorder', methods=['POST'])
def reorder_roles_route():
    token = request.headers.get('Authorization')
    if not token or token != f'Bearer {API_TOKEN}':
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json()
    if not data or 'guild_id' not in data or 'role_ids' not in data:
        return jsonify({'error': 'Invalid data'}), 400

    bot_response = requests.post(
        'http://127.0.0.1:8081/roles/reorder',
        json=data,
        headers={'Authorization': f'Bearer {API_TOKEN}'}
    )

    return jsonify(bot_response.json()), bot_response.status_code

@app.route('/auditlog/<guild_id>/<log_type>', methods=['GET'])
def get_audit_log_route(guild_id, log_type):
    """Forward request to get the audit log from the bot by type."""
    bot_response = requests.get(
        f'http://127.0.0.1:8081/auditlog/{guild_id}/{log_type}',
        headers={'Authorization': f'Bearer {API_TOKEN}'}
    )
    return jsonify(bot_response.json()), bot_response.status_code

@app.route('/welcome/settings/<guild_id>', methods=['GET'])
def get_welcome_settings_route(guild_id):
    """Forward request to get welcome settings from the bot."""
    bot_response = requests.get(
        f'http://127.0.0.1:8081/welcome/settings/{guild_id}',
        headers={'Authorization': f'Bearer {API_TOKEN}'}
    )
    return jsonify(bot_response.json()), bot_response.status_code

@app.route('/welcome/settings', methods=['POST'])
def update_welcome_settings_route():
    """Forward request to update welcome settings on the bot."""
    token = request.headers.get('Authorization')
    if not token or token != f'Bearer {API_TOKEN}':
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json()
    if not data or 'guild_id' not in data:
        return jsonify({'error': 'Invalid data'}), 400

    bot_response = requests.post(
        'http://127.0.0.1:8081/welcome/settings',
        json=data,
        headers={'Authorization': f'Bearer {API_TOKEN}'}
    )

    return jsonify(bot_response.json()), bot_response.status_code

@app.route('/warn', methods=['POST'])
def warn_member_route():
    token = request.headers.get('Authorization')
    if not token or token != f'Bearer {API_TOKEN}':
        return jsonify({'error': 'Unauthorized'}), 401
    data = request.get_json()
    bot_response = requests.post(
        'http://127.0.0.1:8081/warn',
        json=data,
        headers={'Authorization': f'Bearer {API_TOKEN}'}
    )
    return jsonify(bot_response.json()), bot_response.status_code

@app.route('/warnings/<guild_id>/<member_id>', methods=['GET'])
def get_warnings_route(guild_id, member_id):
    bot_response = requests.get(
        f'http://127.0.0.1:8081/warnings/{guild_id}/{member_id}',
        headers={'Authorization': f'Bearer {API_TOKEN}'}
    )
    return jsonify(bot_response.json()), bot_response.status_code

@app.route('/warnings/<guild_id>', methods=['GET'])
def get_all_warnings_route(guild_id):
    bot_response = requests.get(
        f'http://127.0.0.1:8081/warnings/{guild_id}',
        headers={'Authorization': f'Bearer {API_TOKEN}'}
    )
    return jsonify(bot_response.json()), bot_response.status_code

@app.route('/leveling/settings/<guild_id>', methods=['GET'])
def get_leveling_settings_route(guild_id):
    """Forward request to get leveling settings from the bot."""
    bot_response = requests.get(
        f'http://127.0.0.1:8081/leveling/settings/{guild_id}',
        headers={'Authorization': f'Bearer {API_TOKEN}'}
    )
    return jsonify(bot_response.json()), bot_response.status_code

@app.route('/leveling/settings', methods=['POST'])
def update_leveling_settings_route():
    """Forward request to update leveling settings on the bot."""
    token = request.headers.get('Authorization')
    if not token or token != f'Bearer {API_TOKEN}':
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json()
    if not data or 'guild_id' not in data:
        return jsonify({'error': 'Invalid data'}), 400

    bot_response = requests.post(
        'http://127.0.0.1:8081/leveling/settings',
        json=data,
        headers={'Authorization': f'Bearer {API_TOKEN}'}
    )

    return jsonify(bot_response.json()), bot_response.status_code

@app.route('/leveling/leaderboard/<guild_id>', methods=['GET'])
def get_leaderboard_route(guild_id):
    """Forward request to get the leaderboard from the bot."""
    bot_response = requests.get(
        f'http://127.0.0.1:8081/leveling/leaderboard/{guild_id}',
        headers={'Authorization': f'Bearer {API_TOKEN}'}
    )
    return jsonify(bot_response.json()), bot_response.status_code

@app.route('/autoresponder/<guild_id>', methods=['GET'])
def get_auto_responses_route(guild_id):
    """Forward request to get auto-responses from the bot."""
    bot_response = requests.get(
        f'http://127.0.0.1:8081/autoresponder/{guild_id}',
        headers={'Authorization': f'Bearer {API_TOKEN}'}
    )
    return jsonify(bot_response.json()), bot_response.status_code

@app.route('/autoresponder', methods=['POST'])
def add_auto_response_route():
    """Forward request to add an auto-response on the bot."""
    token = request.headers.get('Authorization')
    if not token or token != f'Bearer {API_TOKEN}':
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json()
    bot_response = requests.post(
        'http://127.0.0.1:8081/autoresponder',
        json=data,
        headers={'Authorization': f'Bearer {API_TOKEN}'}
    )
    return jsonify(bot_response.json()), bot_response.status_code

@app.route('/autoresponder', methods=['DELETE'])
def delete_auto_response_route():
    """Forward request to delete an auto-response on the bot."""
    token = request.headers.get('Authorization')
    if not token or token != f'Bearer {API_TOKEN}':
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json()
    bot_response = requests.delete(
        'http://127.0.0.1:8081/autoresponder',
        json=data,
        headers={'Authorization': f'Bearer {API_TOKEN}'}
    )
    return jsonify(bot_response.json()), bot_response.status_code

@app.route('/embed', methods=['POST'])
def send_embed_message_route():
    """Forward request to send an embed message."""
    token = request.headers.get('Authorization')
    if not token or token != f'Bearer {API_TOKEN}':
        return jsonify({'error': 'Unauthorized'}), 401
    
    data = request.get_json()
    
    try:
        bot_response = requests.post(
            'http://127.0.0.1:8081/embed',
            json=data,
            headers={'Authorization': f'Bearer {API_TOKEN}'},
            timeout=10
        )
        bot_response.raise_for_status() # Raise an exception for bad status codes (4xx or 5xx)
        
        # Check if the response from the bot is valid JSON
        if 'application/json' in bot_response.headers.get('Content-Type', ''):
            return jsonify(bot_response.json()), bot_response.status_code
        else:
            return jsonify({'error': 'Invalid response from bot server.'}), 502
            
    except requests.exceptions.HTTPError as e:
        # Handle cases where the bot returns a non-2xx status code
        try:
            # Try to parse the JSON error from the bot's response
            error_json = e.response.json()
            return jsonify(error_json), e.response.status_code
        except json.JSONDecodeError:
            # If the error response isn't JSON, return a generic error
            return jsonify({'error': f'Bot returned status {e.response.status_code} with non-JSON body.'}), 502
            
    except requests.exceptions.RequestException as e:
        # Handle cases where the connection to the bot fails
        return jsonify({'error': f'Could not connect to bot server: {str(e)}'}), 503

if __name__ == '__main__':
    socketio.run(app, debug=True, allow_unsafe_werkzeug=True, port=5001)
