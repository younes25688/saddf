import asyncio
import os
import datetime
import re
import json
from io import BytesIO
from PIL import Image, ImageDraw, ImageFont

import discord
import requests
from aiohttp import web, ClientSession
from dotenv import load_dotenv

from database import (
    initialize_database,
    load_automod_settings_from_db,
    save_automod_settings_to_db,
    add_log_entry_to_db,
    get_audit_logs_from_db,
    add_warning_to_db,
    get_warnings_from_db,
    get_all_warnings_from_db,
    load_welcome_settings_from_db,
    save_welcome_settings_to_db,
    get_leveling_settings,
    save_leveling_settings,
    get_user_level,
    update_user_level,
    get_leaderboard,
    get_auto_responses,
    add_auto_response,
    delete_auto_response,
    add_reaction_role_message,
    add_reaction_role_mapping,
    get_all_reaction_role_messages,
    get_reaction_role_map,
    delete_reaction_role_message,
)

load_dotenv()
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
API_TOKEN = os.getenv("API_TOKEN")
WEBSITE_URL = "http://127.0.0.1:5001/update_stats"

intents = discord.Intents.default()
intents.guilds = True
intents.members = True
intents.presences = True
intents.message_content = True
intents.bans = True
client = discord.Client(intents=intents)
tree = discord.app_commands.CommandTree(client)

# --- متغيرات نظام المستويات والردود التلقائية والأدوار التفاعلية ---
user_message_timestamps = {}
auto_responses_cache = {}
reaction_role_messages_cache = {}
voice_sessions = {} # {guild_id: {user_id: start_time}}

def calculate_xp_for_level(level):
    """يحسب إجمالي نقاط الخبرة المطلوبة للوصول إلى مستوى معين."""
    return 5 * (level**2) + 50 * level + 100

# --- نظام سجلات التدقيق المصنفة ---

ACTION_TO_LOG_TYPE = {
    "Member Banned": "moderation", "Member Kicked": "moderation",
    "Member Timed Out": "moderation", "Member Unbanned": "moderation",
    "Roles Updated": "roles", "Role Created": "roles",
    "Role Deleted": "roles", "Roles Reordered": "roles",
    "Auto-Mod Updated": "settings", "Announcement Sent": "communication",
    "Member Warned": "moderation"
}

def get_log_type_for_action(action):
    """يحدد نوع السجل بناءً على الإجراء."""
    return ACTION_TO_LOG_TYPE.get(action, "general")

def add_log_entry(guild_id, action, details):
    """إضافة إدخال جديد إلى السجل المناسب في قاعدة البيانات."""
    log_type = get_log_type_for_action(action)
    timestamp = datetime.datetime.utcnow().isoformat()
    add_log_entry_to_db(guild_id, log_type, action, details, timestamp)

# --- دالة مساعدة لجمع البيانات ---
def get_guild_stats(guild, include_members=True):
    """يجمع بيانات السيرفر ويجهزها للإرسال."""
    bot_member = guild.get_member(client.user.id)
    
    if not bot_member:
        roles = []
        bot_top_role_pos = 0
    else:
        bot_top_role_pos = bot_member.top_role.position
        # guild.roles is already sorted by position ascending. We filter it and then reverse the result
        # to match Discord's UI (highest role first).
        manageable_roles = [
            role for role in guild.roles
            if not role.is_default() and not role.managed and role.position < bot_top_role_pos
        ]
        roles = [{'id': str(role.id), 'name': role.name} for role in reversed(manageable_roles)]

    members = None
    if include_members:
        members = []
        for member in guild.members:
            is_manageable = False
            if bot_member and not member.bot and member.top_role.position < bot_top_role_pos:
                is_manageable = True
            members.append({
                'id': str(member.id),
                'name': member.name,
                'discriminator': member.discriminator,
                'is_manageable': is_manageable
            })

    text_channels = [{'id': str(channel.id), 'name': channel.name} for channel in guild.text_channels]

    stats = {
        "guild_id": str(guild.id),
        "guild_name": guild.name,
        "guild_icon_url": str(guild.icon.url) if guild.icon else None,
        "member_count": guild.member_count,
        "online_members": sum(1 for m in guild.members if m.status != discord.Status.offline),
        "roles": roles,
        "text_channels": text_channels,
    }
    if members is not None:
        stats["members"] = members
        
    return stats

async def trigger_guild_stats_update(guild_id, guild_obj=None, include_members=True):
    """يرسل تحديثاً فورياً لبيانات سيرفر معين إلى لوحة التحكم."""
    guild = guild_obj or client.get_guild(guild_id)
    if not guild:
        return

    stats = get_guild_stats(guild, include_members=include_members)
    headers = {"Authorization": f"Bearer {API_TOKEN}"}
    async with ClientSession() as session:
        try:
            async with session.post(WEBSITE_URL, json=stats, headers=headers, timeout=10) as response:
                if response.status == 200:
                    print(f"Triggered immediate stats update for guild {guild.name}")
                else:
                    print(f"Error triggering stats update for {guild.name}: Status {response.status}")
        except Exception as e:
            print(f"Exception triggering stats update: {e}")

# --- دوال التحكم من لوحة الويب ---
async def ban_member(request):
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    data = await request.json()
    guild_id, member_id = int(data["guild_id"]), int(data["member_id"])
    guild = client.get_guild(guild_id)
    if not guild: return web.json_response({"error": "Guild not found"}, status=404)
    member = guild.get_member(member_id)
    if not member: return web.json_response({"error": "Member not found"}, status=404)
    
    try:
        await member.ban(reason="Banned from website")
        add_log_entry(guild_id, "Member Banned", f"Banned member {member.name}#{member.discriminator} ({member.id}).")
        asyncio.create_task(trigger_guild_stats_update(guild_id))
        return web.json_response({"success": True})
    except discord.Forbidden: return web.json_response({"error": "Bot does not have permission"}, status=403)
    except Exception as e: return web.json_response({"error": str(e)}, status=500)

async def kick_member(request):
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    data = await request.json()
    guild_id, member_id = int(data["guild_id"]), int(data["member_id"])
    guild = client.get_guild(guild_id)
    if not guild: return web.json_response({"error": "Guild not found"}, status=404)
    member = guild.get_member(member_id)
    if not member: return web.json_response({"error": "Member not found"}, status=404)
    
    try:
        await member.kick(reason="Kicked from website")
        add_log_entry(guild_id, "Member Kicked", f"Kicked member {member.name}#{member.discriminator} ({member.id}).")
        asyncio.create_task(trigger_guild_stats_update(guild_id))
        return web.json_response({"success": True})
    except discord.Forbidden: return web.json_response({"error": "Bot does not have permission"}, status=403)
    except Exception as e: return web.json_response({"error": str(e)}, status=500)

async def timeout_member(request):
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    data = await request.json()
    guild_id, member_id, duration_minutes = int(data["guild_id"]), int(data["member_id"]), int(data["duration"])
    guild = client.get_guild(guild_id)
    if not guild: return web.json_response({"error": "Guild not found"}, status=404)
    member = guild.get_member(member_id)
    if not member: return web.json_response({"error": "Member not found"}, status=404)
    
    try:
        duration = datetime.timedelta(minutes=duration_minutes)
        await member.timeout(duration, reason="Timed out from website")
        add_log_entry(guild_id, "Member Timed Out", f"Timed out member {member.name}#{member.discriminator} ({member.id}) for {duration_minutes} minutes.")
        asyncio.create_task(trigger_guild_stats_update(guild_id))
        return web.json_response({"success": True})
    except discord.Forbidden: return web.json_response({"error": "Bot does not have permission"}, status=403)
    except Exception as e: return web.json_response({"error": str(e)}, status=500)

async def get_member_details(request):
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    guild_id, member_id = int(request.match_info["guild_id"]), int(request.match_info["member_id"])
    guild = client.get_guild(guild_id)
    if not guild: return web.json_response({"error": "Guild not found"}, status=404)
    member = guild.get_member(member_id)
    if not member: return web.json_response({"error": "Member not found"}, status=404)

    bot_member = guild.get_member(client.user.id)
    bot_top_role_pos = bot_member.top_role.position if bot_member else 0
    is_manageable = bot_member and not member.bot and member.top_role.position < bot_top_role_pos

    roles_display = [role.name for role in member.roles if role.name != '@everyone']
    member_role_ids = [str(role.id) for role in member.roles]
    
    # Sort roles from highest position to lowest to match Discord's UI
    manageable_roles = [role for role in guild.roles if role.name != '@everyone' and role.position < bot_top_role_pos]
    manageable_roles.sort(key=lambda r: r.position, reverse=True)
    all_roles = [{'id': str(role.id), 'name': role.name} for role in manageable_roles]
    
    avatar_url = str(member.avatar.url) if member.avatar else str(member.default_avatar.url)

    return web.json_response({
        "name": member.name, 
        "discriminator": member.discriminator, 
        "avatar_url": avatar_url,
        "roles_display": roles_display,
        "member_role_ids": member_role_ids,
        "all_roles": all_roles,
        "joined_at": member.joined_at.isoformat() if member.joined_at else None,
        "is_manageable": is_manageable
    })

async def manage_member_roles(request):
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    data = await request.json()
    guild_id, member_id, target_role_ids_str = int(data["guild_id"]), int(data["member_id"]), data.get("roles", [])
    guild = client.get_guild(guild_id)
    if not guild: return web.json_response({"error": "Guild not found"}, status=404)
    member = guild.get_member(member_id)
    if not member: return web.json_response({"error": "Member not found"}, status=404)

    try:
        final_roles = []
        bot_member = guild.get_member(client.user.id)
        if not bot_member: return web.json_response({"error": "Bot is not in the guild?"}, status=500)
        bot_top_role = bot_member.top_role
        
        for role in member.roles:
            if role.managed or role.position >= bot_top_role.position or role.id == guild.id:
                final_roles.append(role)
        
        for role_id_str in target_role_ids_str:
            role = guild.get_role(int(role_id_str))
            if role and role not in final_roles and role.position < bot_top_role.position:
                final_roles.append(role)

        await member.edit(roles=final_roles, reason="Roles updated from website")
        add_log_entry(guild_id, "Roles Updated", f"Updated roles for member {member.name}#{member.discriminator} ({member.id}).")
        # Run the stats update in the background so we can return a response immediately
        asyncio.create_task(trigger_guild_stats_update(guild_id))
        return web.json_response({"success": True})
    
    except discord.Forbidden as e: return web.json_response({"error": f"Permission Error: {e.text}"}, status=403)
    except discord.HTTPException as e: return web.json_response({"error": f"Discord API Error: {e.text} (Code: {e.code})"}, status=e.status)
    except Exception as e: return web.json_response({"error": f"An unexpected error occurred: {str(e)}"}, status=500)

async def send_announcement(request):
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    data = await request.json()
    guild_id, channel_id, message = int(data["guild_id"]), int(data["channel_id"]), data["message"]
    guild = client.get_guild(guild_id)
    if not guild: return web.json_response({"error": "Guild not found"}, status=404)
    channel = guild.get_channel(channel_id)
    if not channel or not isinstance(channel, discord.TextChannel): return web.json_response({"error": "Text channel not found"}, status=404)

    try:
        await channel.send(message)
        add_log_entry(guild_id, "Announcement Sent", f"Sent announcement to #{channel.name}: '{message[:50]}...'")
        return web.json_response({"success": True})
    except discord.Forbidden: return web.json_response({"error": "Bot does not have permission to send messages"}, status=403)
    except Exception as e: return web.json_response({"error": str(e)}, status=500)

async def get_banned_users(request):
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    guild_id = int(request.match_info["guild_id"])
    guild = client.get_guild(guild_id)
    if not guild: return web.json_response({"error": "Guild not found"}, status=404)

    try:
        banned_users = [entry.user async for entry in guild.bans()]
        banned_list = [{"id": str(user.id), "name": user.name, "discriminator": user.discriminator} for user in banned_users]
        return web.json_response(banned_list)
    except discord.Forbidden: return web.json_response({"error": "Bot does not have permission"}, status=403)
    except Exception as e: return web.json_response({"error": str(e)}, status=500)

async def unban_member(request):
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    data = await request.json()
    guild_id, member_id = int(data["guild_id"]), int(data["member_id"])
    guild = client.get_guild(guild_id)
    if not guild: return web.json_response({"error": "Guild not found"}, status=404)

    try:
        user = await client.fetch_user(member_id)
        await guild.unban(user, reason="Unbanned from website")
        add_log_entry(guild_id, "Member Unbanned", f"Unbanned member {user.name}#{user.discriminator} ({member_id}).")
        asyncio.create_task(trigger_guild_stats_update(guild_id))
        return web.json_response({"success": True})
    except discord.NotFound: return web.json_response({"error": "Banned user not found"}, status=404)
    except discord.Forbidden: return web.json_response({"error": "Bot does not have permission"}, status=403)
    except Exception as e: return web.json_response({"error": str(e)}, status=500)

# --- AutoMod Settings API ---
async def get_automod_settings(request):
    """يجلب إعدادات الإشراف التلقائي لسيرفر معين."""
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    guild_id = request.match_info["guild_id"]
    settings = load_automod_settings_from_db(guild_id)
    return web.json_response(settings)

async def update_automod_settings(request):
    """يحدّث إعدادات الإشراف التلقائي لسيرفر معين."""
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    data = await request.json()
    guild_id = data.get("guild_id")
    if not guild_id: return web.json_response({"error": "Guild ID is required"}, status=400)

    settings = {
        "banned_words": [word.lower() for word in data.get("banned_words", [])],
        "immune_roles": data.get("immune_roles", [])
    }
    save_automod_settings_to_db(guild_id, settings)
    add_log_entry(guild_id, "Auto-Mod Updated", "Updated banned words and/or immune roles.")
    return web.json_response({"success": True})

async def create_role(request):
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    data = await request.json()
    guild_id, role_name = int(data["guild_id"]), data["role_name"]
    guild = client.get_guild(guild_id)
    if not guild: return web.json_response({"error": "Guild not found"}, status=404)

    try:
        new_role = await guild.create_role(name=role_name, reason="Created from website")
        add_log_entry(guild_id, "Role Created", f"Created role '{new_role.name}'.")
        asyncio.create_task(trigger_guild_stats_update(guild_id))
        return web.json_response({
            "success": True,
            "role": {"id": str(new_role.id), "name": new_role.name}
        })
    except discord.Forbidden: return web.json_response({"error": "Bot does not have permission to create roles"}, status=403)
    except Exception as e: return web.json_response({"error": str(e)}, status=500)

async def delete_role(request):
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    data = await request.json()
    guild_id, role_id = int(data["guild_id"]), int(data["role_id"])
    guild = client.get_guild(guild_id)
    if not guild: return web.json_response({"error": "Guild not found"}, status=404)
    role = guild.get_role(role_id)
    if not role: return web.json_response({"error": "Role not found"}, status=404)

    try:
        role_name = role.name
        await role.delete(reason="Deleted from website")
        add_log_entry(guild_id, "Role Deleted", f"Deleted role '{role_name}'.")
        asyncio.create_task(trigger_guild_stats_update(guild_id))
        return web.json_response({"success": True})
    except discord.Forbidden: return web.json_response({"error": "Bot does not have permission to delete this role"}, status=403)
    except Exception as e: return web.json_response({"error": str(e)}, status=500)

async def reorder_roles(request):
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    data = await request.json()
    guild_id = int(data["guild_id"])
    ordered_role_ids = [int(role_id) for role_id in data["role_ids"]]
    
    guild = client.get_guild(guild_id)
    if not guild: return web.json_response({"error": "Guild not found"}, status=404)

    try:
        bot_member = guild.get_member(client.user.id)
        if not bot_member: return web.json_response({"error": "Bot not in guild"}, status=500)
        
        # The highest position the bot can assign a role to is just below its own top role.
        highest_manageable_pos = bot_member.top_role.position - 1
        
        positions = {}
        for index, role_id in enumerate(ordered_role_ids):
            role = guild.get_role(role_id)
            if role:
                # Assign positions descending from the highest manageable position.
                new_position = highest_manageable_pos - index
                positions[role] = new_position if new_position > 0 else 1

        await guild.edit_role_positions(positions=positions, reason="Reordered from website")
        add_log_entry(guild_id, "Roles Reordered", "Changed the order of roles.")
        asyncio.create_task(trigger_guild_stats_update(guild_id))
        return web.json_response({"success": True})
    except (discord.Forbidden, discord.HTTPException) as e:
        return web.json_response({"error": f"Discord API Error: {e}. Make sure the bot's role is higher than the roles you are trying to manage."}, status=403)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return web.json_response({"error": f"An unexpected error occurred: {str(e)}"}, status=500)

async def warn_member(request):
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    data = await request.json()
    guild_id, member_id, reason = int(data["guild_id"]), int(data["member_id"]), data.get("reason", "No reason provided.")
    
    guild = client.get_guild(guild_id)
    if not guild: return web.json_response({"error": "Guild not found"}, status=404)
    member = guild.get_member(member_id)
    if not member: return web.json_response({"error": "Member not found"}, status=404)

    try:
        timestamp = datetime.datetime.utcnow().isoformat()
        # For now, moderator is just "Website". This can be improved with authentication.
        add_warning_to_db(guild_id, member_id, "Website", reason, timestamp)
        add_log_entry(guild_id, "Member Warned", f"Warned member {member.name}#{member.discriminator} ({member.id}). Reason: {reason}")
        
        # Optionally, DM the user about the warning
        try:
            await member.send(f"You have received a warning in **{guild.name}**.\n**Reason:** {reason}")
        except discord.Forbidden:
            print(f"Could not DM user {member.name}, they may have DMs disabled.")

        return web.json_response({"success": True})
    except Exception as e:
        return web.json_response({"error": f"An unexpected error occurred: {str(e)}"}, status=500)

async def get_member_warnings(request):
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    guild_id = request.match_info["guild_id"]
    member_id = request.match_info["member_id"]
    
    warnings = get_warnings_from_db(guild_id, member_id)
    return web.json_response(warnings)

async def get_all_warnings(request):
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    guild_id = int(request.match_info["guild_id"])
    guild = client.get_guild(guild_id)
    if not guild: return web.json_response({"error": "Guild not found"}, status=404)

    warnings_data = get_all_warnings_from_db(guild_id)
    
    enriched_warnings = []
    for warn in warnings_data:
        user = guild.get_member(int(warn['user_id']))
        user_name = f"{user.name}#{user.discriminator}" if user else f"Unknown User ({warn['user_id']})"
        enriched_warnings.append({
            "user_name": user_name,
            "moderator_id": warn["moderator_id"],
            "reason": warn["reason"],
            "timestamp": warn["timestamp"]
        })
        
    return web.json_response(enriched_warnings)

# --- Welcome/Goodbye Settings API ---
async def get_welcome_settings(request):
    """يجلب إعدادات رسائل الترحيب والمغادرة لسيرفر معين."""
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    guild_id = request.match_info["guild_id"]
    settings = load_welcome_settings_from_db(guild_id)
    if settings is None:
        # Provide default settings if none are found
        settings = {
            "channel_id": "", "welcome_message": "Welcome {member} to {guild}!",
            "goodbye_message": "Goodbye {member}!", "welcome_enabled": True, "goodbye_enabled": True
        }
    return web.json_response(settings)

async def update_welcome_settings(request):
    """يحدّث إعدادات رسائل الترحيب والمغادرة لسيرفر معين."""
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    data = await request.json()
    guild_id = data.get("guild_id")
    if not guild_id: return web.json_response({"error": "Guild ID is required"}, status=400)

    settings = {
        "channel_id": data.get("channel_id"),
        "welcome_message": data.get("welcome_message"),
        "goodbye_message": data.get("goodbye_message"),
        "welcome_enabled": data.get("welcome_enabled", True),
        "goodbye_enabled": data.get("goodbye_enabled", True)
    }
    save_welcome_settings_to_db(guild_id, settings)
    add_log_entry(guild_id, "settings", "Updated welcome/goodbye messages.")
    return web.json_response({"success": True})

# --- Leveling System API ---
async def get_leveling_settings_api(request):
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    guild_id = request.match_info["guild_id"]
    settings = get_leveling_settings(guild_id)
    return web.json_response(settings)

async def update_leveling_settings_api(request):
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    data = await request.json()
    guild_id = data.get("guild_id")
    if not guild_id: return web.json_response({"error": "Guild ID is required"}, status=400)
    settings = {
        "enabled": data.get("enabled"),
        "xp_per_message": data.get("xp_per_message"),
        "cooldown_seconds": data.get("cooldown_seconds"),
        "xp_per_minute_in_voice": data.get("xp_per_minute_in_voice")
    }
    save_leveling_settings(guild_id, settings)
    add_log_entry(guild_id, "settings", "Updated leveling system settings.")
    return web.json_response({"success": True})

async def get_leaderboard_api(request):
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    guild_id = request.match_info["guild_id"]
    guild = client.get_guild(int(guild_id))
    if not guild: return web.json_response({"error": "Guild not found"}, status=404)
    
    leaderboard_data = get_leaderboard(guild_id)
    enriched_leaderboard = []
    for entry in leaderboard_data:
        user = guild.get_member(int(entry['user_id']))
        if user:
            enriched_leaderboard.append({
                "user_name": f"{user.name}#{user.discriminator}",
                "level": entry["level"],
                "xp": entry["xp"]
            })
    return web.json_response(enriched_leaderboard)

# --- Auto-Responder API ---
async def get_auto_responses_api(request):
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    guild_id = request.match_info["guild_id"]
    responses = get_auto_responses(guild_id)
    return web.json_response(responses)

async def add_auto_response_api(request):
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    data = await request.json()
    guild_id, trigger, response = data.get("guild_id"), data.get("trigger"), data.get("response")
    if not all([guild_id, trigger, response]):
        return web.json_response({"error": "Missing required fields"}, status=400)
    
    success = add_auto_response(guild_id, trigger, response)
    if success:
        # Update cache
        if guild_id not in auto_responses_cache:
            auto_responses_cache[guild_id] = {}
        auto_responses_cache[guild_id][trigger.lower()] = response
        add_log_entry(guild_id, "settings", f"Added auto-response for '{trigger}'.")
        return web.json_response({"success": True})
    else:
        return web.json_response({"error": "Trigger already exists"}, status=409)

async def delete_auto_response_api(request):
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    data = await request.json()
    response_id = data.get("id")
    guild_id = data.get("guild_id") # Needed to clear cache
    trigger = data.get("trigger")   # Needed to clear cache
    if not response_id or not guild_id or not trigger:
        return web.json_response({"error": "Missing required fields"}, status=400)

    delete_auto_response(response_id)
    # Update cache
    if guild_id in auto_responses_cache and trigger.lower() in auto_responses_cache[guild_id]:
        del auto_responses_cache[guild_id][trigger.lower()]
    add_log_entry(guild_id, "settings", f"Deleted auto-response for '{trigger}'.")
    return web.json_response({"success": True})

# --- Reaction Roles API ---
async def create_reaction_role_api(request):
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    data = await request.json()
    guild_id, channel_id, title, roles_map = data.get("guild_id"), data.get("channel_id"), data.get("title"), data.get("roles_map")
    if not all([guild_id, channel_id, title, roles_map]):
        return web.json_response({"error": "Missing required fields"}, status=400)

    guild = client.get_guild(int(guild_id))
    channel = guild.get_channel(int(channel_id)) if guild else None
    if not channel: return web.json_response({"error": "Channel not found"}, status=404)

    try:
        embed = discord.Embed(title=title, description="React with the emojis below to get your roles!", color=discord.Color.blue())
        for emoji, role_id in roles_map.items():
            role = guild.get_role(int(role_id))
            if role:
                embed.add_field(name=f"{emoji}", value=f"{role.mention}", inline=True)
        
        message = await channel.send(embed=embed)
        for emoji in roles_map.keys():
            await message.add_reaction(emoji)

        # Save to DB and cache
        add_reaction_role_message(message.id, guild.id, channel.id, title)
        reaction_role_messages_cache[str(message.id)] = {"guild_id": str(guild.id), "roles": {}}
        for emoji, role_id in roles_map.items():
            add_reaction_role_mapping(message.id, emoji, role_id)
            reaction_role_messages_cache[str(message.id)]["roles"][emoji] = str(role_id)
        
        add_log_entry(guild_id, "roles", f"Created reaction role message: '{title}'.")
        return web.json_response({"success": True, "message_id": str(message.id)})
    except discord.Forbidden:
        return web.json_response({"error": "Bot lacks permissions to send messages or add reactions."}, status=403)
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)

async def get_reaction_roles_api(request):
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    guild_id = request.match_info["guild_id"]
    # This is a simplified getter. A real implementation might return more details.
    messages = [msg_id for msg_id, data in reaction_role_messages_cache.items() if data["guild_id"] == guild_id]
    return web.json_response(messages)

async def delete_reaction_role_api(request):
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    data = await request.json()
    message_id = data.get("message_id")
    if not message_id: return web.json_response({"error": "Message ID is required"}, status=400)

    # Delete from DB and cache
    delete_reaction_role_message(message_id)
    if message_id in reaction_role_messages_cache:
        guild_id = reaction_role_messages_cache[message_id]["guild_id"]
        del reaction_role_messages_cache[message_id]
        add_log_entry(guild_id, "roles", f"Deleted reaction role message {message_id}.")

    # Optionally, try to delete the message from Discord itself
    # This requires fetching channel and message, which might fail if they are old.
    # For simplicity, we'll skip that for now.

    return web.json_response({"success": True})

# --- Embed Message API ---
async def send_embed_message(request):
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    data = await request.json()
    guild_id, channel_id, embed_data = data.get("guild_id"), data.get("channel_id"), data.get("embed")
    if not all([guild_id, channel_id, embed_data]):
        return web.json_response({"error": "Missing required fields"}, status=400)

    guild = client.get_guild(int(guild_id))
    channel = guild.get_channel(int(channel_id)) if guild else None
    if not channel: return web.json_response({"error": "Channel not found"}, status=404)

    try:
        # Convert hex color string to integer
        if 'color' in embed_data and isinstance(embed_data['color'], str):
            embed_data['color'] = int(embed_data['color'].replace("#", ""), 16)
            
        embed = discord.Embed.from_dict(embed_data)
        await channel.send(embed=embed)
        add_log_entry(guild_id, "communication", f"Sent embed message to #{channel.name}.")
        return web.json_response({"success": True})
    except discord.Forbidden:
        return web.json_response({"error": "Bot lacks permissions to send messages in this channel."}, status=403)
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)

async def run_bot():
    await client.start(DISCORD_TOKEN)

async def get_audit_log(request):
    """جلب سجلات التدقيق لسيرفر معين حسب النوع."""
    if request.headers.get("Authorization") != f"Bearer {API_TOKEN}": return web.json_response({"error": "Unauthorized"}, status=401)
    guild_id = request.match_info["guild_id"]
    log_type = request.match_info.get("log_type", "all")
    
    logs = get_audit_logs_from_db(guild_id, log_type)
    return web.json_response(logs)

async def run_webserver():
    app = web.Application()
    routes = [
        ("POST", "/ban", ban_member), ("POST", "/kick", kick_member),
        ("POST", "/timeout", timeout_member), ("GET", "/member/{guild_id}/{member_id}", get_member_details),
        ("POST", "/announcement", send_announcement), ("POST", "/roles", manage_member_roles),
        ("GET", "/banned/{guild_id}", get_banned_users), ("POST", "/unban", unban_member),
        ("GET", "/automod/settings/{guild_id}", get_automod_settings),
        ("POST", "/automod/settings", update_automod_settings),
        ("POST", "/role", create_role), ("DELETE", "/role", delete_role),
        ("POST", "/roles/reorder", reorder_roles),
        ("GET", "/auditlog/{guild_id}/{log_type}", get_audit_log),
        ("POST", "/warn", warn_member),
        ("GET", "/warnings/{guild_id}/{member_id}", get_member_warnings),
        ("GET", "/warnings/{guild_id}", get_all_warnings),
        ("GET", "/welcome/settings/{guild_id}", get_welcome_settings),
        ("POST", "/welcome/settings", update_welcome_settings),
        ("GET", "/leveling/settings/{guild_id}", get_leveling_settings_api),
        ("POST", "/leveling/settings", update_leveling_settings_api),
        ("GET", "/leveling/leaderboard/{guild_id}", get_leaderboard_api),
        ("GET", "/autoresponder/{guild_id}", get_auto_responses_api),
        ("POST", "/autoresponder", add_auto_response_api),
        ("DELETE", "/autoresponder", delete_auto_response_api),
        ("GET", "/reaction-roles/{guild_id}", get_reaction_roles_api),
        ("POST", "/reaction-roles", create_reaction_role_api),
        ("DELETE", "/reaction-roles", delete_reaction_role_api),
        ("POST", "/embed", send_embed_message)
    ]
    for method, path, handler in routes:
        app.router.add_route(method, path, handler)
    
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 8081)
    await site.start()
    print("Web server started on http://127.0.0.1:8081")

@client.event
async def on_ready():
    print(f"Logged in as {client.user}")
    initialize_database()
    # Load all caches on startup
    for guild in client.guilds:
        guild_id = str(guild.id)
        # Auto-responses
        responses = get_auto_responses(guild_id)
        auto_responses_cache[guild_id] = {item['trigger'].lower(): item['response'] for item in responses}
    # Reaction roles
    messages = get_all_reaction_role_messages()
    for msg in messages:
        msg_id = str(msg['message_id'])
        role_map = get_reaction_role_map(msg_id)
        reaction_role_messages_cache[msg_id] = {"guild_id": str(msg['guild_id']), "roles": role_map}

    print("Database initialized and caches loaded.")
    
    # Send initial full stats for all guilds on startup to populate the cache
    for guild in client.guilds:
        asyncio.create_task(trigger_guild_stats_update(guild.id, include_members=True))
        
    await tree.sync()
    print("Command tree synced.")
    client.loop.create_task(update_voice_xp_task())

# --- Social Commands ---
@tree.command(name="rank", description="Displays your current level and XP.")
async def rank(interaction: discord.Interaction):
    guild_id = str(interaction.guild.id)
    user_id = str(interaction.user.id)
    
    level_data = get_user_level(guild_id, user_id)
    xp_for_next_level = calculate_xp_for_level(level_data['level'])
    
    embed = discord.Embed(title=f"Rank for {interaction.user.name}", color=discord.Color.gold())
    embed.add_field(name="Level", value=level_data['level'], inline=True)
    embed.add_field(name="XP", value=f"{level_data['xp']} / {xp_for_next_level}", inline=True)
    
    await interaction.response.send_message(embed=embed, ephemeral=True)

@tree.command(name="leaderboard", description="Shows the server's leaderboard.")
async def leaderboard(interaction: discord.Interaction):
    guild_id = str(interaction.guild.id)
    leaderboard_data = get_leaderboard(guild_id, limit=10)
    
    embed = discord.Embed(title=f"Leaderboard for {interaction.guild.name}", color=discord.Color.purple())
    
    description = ""
    for i, entry in enumerate(leaderboard_data):
        user = interaction.guild.get_member(int(entry['user_id']))
        user_name = user.mention if user else f"Unknown User ({entry['user_id']})"
        description += f"**{i+1}.** {user_name} - Level {entry['level']} ({entry['xp']} XP)\n"
        
    if not description:
        description = "The leaderboard is empty!"
        
    embed.description = description
    await interaction.response.send_message(embed=embed, ephemeral=True)

@client.event
async def on_presence_update(before, after):
    if before.status != after.status:
        guild = after.guild
        if guild:
            # Send a lightweight update without the full member list for performance.
            await trigger_guild_stats_update(guild.id, include_members=False)

@client.event
async def on_member_join(member):
    """يتم تفعيله عند انضمام عضو جديد إلى السيرفر."""
    guild = member.guild
    # Trigger a full update to refresh the member list
    asyncio.create_task(trigger_guild_stats_update(guild.id))
    
    settings = load_welcome_settings_from_db(str(guild.id))
    
    if settings and settings["welcome_enabled"] and settings["channel_id"]:
        channel = guild.get_channel(int(settings["channel_id"]))
        if channel:
            message = settings["welcome_message"].format(member=member.mention, guild=guild.name)
            try:
                await channel.send(message)
                add_log_entry(str(guild.id), "communication", f"Sent welcome message for {member.name}.")
            except discord.Forbidden:
                print(f"Missing permissions to send welcome message in {channel.name}")

@client.event
async def on_member_remove(member):
    """يتم تفعيله عند مغادرة عضو من السيرفر."""
    guild = member.guild
    # Trigger a full update to refresh the member list
    asyncio.create_task(trigger_guild_stats_update(guild.id))

    settings = load_welcome_settings_from_db(str(guild.id))
    
    if settings and settings["goodbye_enabled"] and settings["channel_id"]:
        channel = guild.get_channel(int(settings["channel_id"]))
        if channel:
            message = settings["goodbye_message"].format(member=member.name, guild=guild.name)
            try:
                await channel.send(message)
                add_log_entry(str(guild.id), "communication", f"Sent goodbye message for {member.name}.")
            except discord.Forbidden:
                print(f"Missing permissions to send goodbye message in {channel.name}")

@client.event
async def on_message(message):
    if message.author.bot or not message.guild:
        return

    guild_id = str(message.guild.id)
    user_id = str(message.author.id)
    
    # --- أمر بطاقة المستوى ---
    if message.content.lower().startswith('id'):
        target_user = None
        parts = message.content.split()
        if len(parts) > 1:
            # Check for mention
            if message.mentions:
                target_user = message.mentions[0]
            # Check for ID
            else:
                try:
                    user_id = int(parts[1])
                    target_user = await message.guild.fetch_member(user_id)
                except (ValueError, discord.NotFound):
                    await message.channel.send("User not found.", delete_after=10)
                    return
        else:
            target_user = message.author

        if target_user:
            try:
                card_image = await asyncio.to_thread(create_rank_card, target_user)
                await message.channel.send(file=discord.File(card_image, 'rank_card.png'))
            except Exception as e:
                print(f"Error creating rank card: {e}")
                await message.channel.send("Sorry, I couldn't create the rank card.", delete_after=10)
        return # Stop processing after the command

    # --- الردود التلقائية ---
    if guild_id in auto_responses_cache:
        trigger = message.content.lower()
        if trigger in auto_responses_cache[guild_id]:
            await message.channel.send(auto_responses_cache[guild_id][trigger])
            return # Stop processing other things if a response is sent

    # --- نظام المستويات ---
    leveling_settings = get_leveling_settings(guild_id)
    if leveling_settings["enabled"]:
        now = datetime.datetime.utcnow()
        cooldown = datetime.timedelta(seconds=leveling_settings["cooldown_seconds"])
        
        last_message_time = user_message_timestamps.get(guild_id, {}).get(user_id)
        
        if not last_message_time or now - last_message_time > cooldown:
            user_level_data = get_user_level(guild_id, user_id)
            user_level_data["xp"] += leveling_settings["xp_per_message"]
            
            xp_for_next_level = calculate_xp_for_level(user_level_data["level"])
            
            if user_level_data["xp"] >= xp_for_next_level:
                user_level_data["level"] += 1
                # Level up message has been removed as requested.

            update_user_level(
                guild_id, user_id,
                user_level_data["xp"], user_level_data["level"],
                user_level_data["voice_xp"], user_level_data["voice_level"]
            )
            
            if guild_id not in user_message_timestamps:
                user_message_timestamps[guild_id] = {}
            user_message_timestamps[guild_id][user_id] = now

    # --- الإشراف التلقائي ---
    settings = load_automod_settings_from_db(guild_id)
    if not settings or not settings.get("banned_words"):
        return

    # Check if the author has an immune role
    immune_role_ids = {int(r_id) for r_id in settings.get("immune_roles", [])}
    author_role_ids = {role.id for role in message.author.roles}
    if immune_role_ids.intersection(author_role_ids):
        return

    banned_list = settings.get("banned_words", [])
    if not banned_list:
        return

    # Create a regex pattern to match any of the banned words as whole words.
    pattern = r'\b(' + '|'.join(re.escape(word) for word in banned_list) + r')\b'

    if re.search(pattern, message.content, re.IGNORECASE):
        try:
            await message.delete()
            await message.channel.send(
                f"{message.author.mention}, your message was deleted for containing a banned word.",
                delete_after=5
            )
        except discord.Forbidden:
            print(f"Missing permissions to delete message in {message.channel.name}")
        except Exception as e:
            print(f"Error handling on_message: {e}")

@client.event
async def on_raw_reaction_add(payload):
    if payload.user_id == client.user.id: return
    
    message_id = str(payload.message_id)
    if message_id in reaction_role_messages_cache:
        cached_message = reaction_role_messages_cache[message_id]
        emoji = str(payload.emoji)
        
        if emoji in cached_message["roles"]:
            guild = client.get_guild(payload.guild_id)
            if not guild: return
            
            role_id = cached_message["roles"][emoji]
            role = guild.get_role(int(role_id))
            if not role: return
            
            member = guild.get_member(payload.user_id)
            if not member: return
            
            try:
                await member.add_roles(role, reason="Reaction Role")
            except discord.Forbidden:
                print(f"Failed to add role {role.name} to {member.name} in {guild.name}")

@client.event
async def on_raw_reaction_remove(payload):
    if payload.user_id == client.user.id: return

    message_id = str(payload.message_id)
    if message_id in reaction_role_messages_cache:
        cached_message = reaction_role_messages_cache[message_id]
        emoji = str(payload.emoji)

        if emoji in cached_message["roles"]:
            guild = client.get_guild(payload.guild_id)
            if not guild: return

            role_id = cached_message["roles"][emoji]
            role = guild.get_role(int(role_id))
            if not role: return

            member = guild.get_member(payload.user_id)
            if not member: return
            
            try:
                # Check if member still has the role before trying to remove
                if role in member.roles:
                    await member.remove_roles(role, reason="Reaction Role")
            except discord.Forbidden:
                print(f"Failed to remove role {role.name} from {member.name} in {guild.name}")

# --- Voice XP System ---
async def update_voice_xp_task():
    """مهمة تعمل في الخلفية لمنح نقاط خبرة للمستخدمين في القنوات الصوتية."""
    await client.wait_until_ready()
    while not client.is_closed():
        await asyncio.sleep(60) # Run every minute
        now = datetime.datetime.utcnow()
        for guild_id, users in voice_sessions.items():
            guild = client.get_guild(int(guild_id))
            if not guild: continue
            
            leveling_settings = get_leveling_settings(guild_id)
            if not leveling_settings["enabled"]: continue

            xp_to_add = leveling_settings.get("xp_per_minute_in_voice", 10)
            
            for user_id, start_time in list(users.items()):
                member = guild.get_member(int(user_id))
                # Check if member is still in a valid voice state
                if not member or not member.voice or member.voice.channel is None or member.voice.afk:
                    del users[user_id]
                    continue

                user_level_data = get_user_level(guild_id, user_id)
                user_level_data["voice_xp"] += xp_to_add
                
                xp_for_next_level = calculate_xp_for_level(user_level_data["voice_level"])
                
                if user_level_data["voice_xp"] >= xp_for_next_level:
                    user_level_data["voice_level"] += 1
                    # You could send a level up message here too
                
                update_user_level(
                    guild_id, user_id,
                    user_level_data["xp"], user_level_data["level"],
                    user_level_data["voice_xp"], user_level_data["voice_level"]
                )

@client.event
async def on_guild_update(before, after):
    """
    يتم تفعيله عند تحديث إعدادات السيرفر، بما في ذلك ترتيب الأدوار.
    """
    # The `guild.roles` list is sorted by position. Comparing the 'before' and 'after'
    # lists is a reliable way to detect if roles were added, removed, or reordered.
    if before.roles != after.roles:
        print(f"Role list or order changed in guild {after.name}. Triggering stats update.")
        # Pass the 'after' object directly to ensure we have the latest data and avoid cache issues.
        await trigger_guild_stats_update(after.id, guild_obj=after)

@client.event
async def on_guild_role_create(role):
    """
    يتم تفعيله عند إنشاء دور جديد.
    """
    print(f"Role '{role.name}' created in guild {role.guild.name}. Triggering stats update.")
    await trigger_guild_stats_update(role.guild.id, guild_obj=role.guild)

@client.event
async def on_guild_role_delete(role):
    """
    يتم تفعيله عند حذف دور.
    """
    print(f"Role '{role.name}' deleted in guild {role.guild.name}. Triggering stats update.")
    await trigger_guild_stats_update(role.guild.id, guild_obj=role.guild)

@client.event
async def on_guild_role_update(before, after):
    """
    يتم تفعيله عند تحديث دور، بما في ذلك تغيير الموضع.
    """
    if before.position != after.position or before.name != after.name:
        print(f"Role '{after.name}' updated in guild {after.guild.name}. Triggering stats update.")
        await trigger_guild_stats_update(after.guild.id)

@client.event
async def on_voice_state_update(member, before, after):
    """يتم تفعيله عند تغيير حالة الصوت للمستخدم."""
    guild_id = str(member.guild.id)
    user_id = str(member.id)

    if guild_id not in voice_sessions:
        voice_sessions[guild_id] = {}

    # User joins a voice channel or is no longer AFK
    if after.channel and not after.afk:
        if user_id not in voice_sessions[guild_id]:
            voice_sessions[guild_id][user_id] = datetime.datetime.utcnow()
    # User leaves a voice channel or becomes AFK
    elif (before.channel and not after.channel) or (after.channel and after.afk):
        if user_id in voice_sessions[guild_id]:
            del voice_sessions[guild_id][user_id]

# --- Rank Card Generation ---
def create_rank_card(member: discord.Member) -> BytesIO:
    """
    ينشئ بطاقة مستوى للمستخدم المحدد.
    """
    guild_id = str(member.guild.id)
    user_id = str(member.id)
    user_data = get_user_level(guild_id, user_id)

    # --- المسارات والأبعاد والألوان ---
    width, height = 900, 250
    bg_color = (48, 51, 57, 255)
    bar_bg_color = (78, 82, 89)
    text_xp_color = (114, 137, 218)
    voice_xp_color = (67, 181, 129)
    text_color = (255, 255, 255)
    font_path = "C:/Windows/Fonts/arial.ttf"
    font_bold_path = "C:/Windows/Fonts/arialbd.ttf"
    background_path = os.path.join(os.path.dirname(__file__), 'rank_card_bg.png')

    # --- تحميل صورة الخلفية أو إنشاء خلفية بلون ثابت ---
    try:
        base_img = Image.open(background_path).convert("RGBA").resize((width, height))
    except FileNotFoundError:
        base_img = Image.new('RGBA', (width, height), color=bg_color)
    
    draw_img = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(draw_img)

    # --- إضافة طبقة شبه شفافة لتحسين القراءة ---
    overlay_color = (0, 0, 0, 128)
    draw.rounded_rectangle((220, 20, width - 20, height - 20), radius=20, fill=overlay_color)

    # --- تحميل الخطوط ---
    try:
        font_bold = ImageFont.truetype(font_bold_path, 36)
        font_regular = ImageFont.truetype(font_path, 24)
        font_small = ImageFont.truetype(font_path, 18)
    except IOError:
        print("Font files not found in C:/Windows/Fonts/. Falling back to default.")
        font_bold = ImageFont.load_default()
        font_regular = ImageFont.load_default()
        font_small = ImageFont.load_default()

    # --- رسم اسم المستخدم ---
    draw.text((240, 30), member.display_name, font=font_bold, fill=text_color)

    # --- رسم مستوى وخبرة النص ---
    text_level = user_data['level']
    text_xp = user_data['xp']
    text_xp_next = calculate_xp_for_level(text_level)
    text_progress = min(text_xp / text_xp_next, 1.0) if text_xp_next > 0 else 0

    draw.text((240, 90), f"LVL {text_level} (Text)", font=font_regular, fill=text_color)
    draw.rectangle((410, 95, 870, 120), fill=bar_bg_color)
    if text_progress > 0:
        draw.rectangle((410, 95, 410 + (460 * text_progress), 120), fill=text_xp_color)
    xp_text = f"{text_xp} / {text_xp_next} XP"
    xp_text_width = draw.textlength(xp_text, font=font_small)
    draw.text((640 - (xp_text_width / 2), 98), xp_text, font=font_small, fill=text_color)

    # --- رسم مستوى وخبرة الصوت ---
    voice_level = user_data['voice_level']
    voice_xp = user_data['voice_xp']
    voice_xp_next = calculate_xp_for_level(voice_level)
    voice_progress = min(voice_xp / voice_xp_next, 1.0) if voice_xp_next > 0 else 0

    draw.text((240, 150), f"LVL {voice_level} (Voice)", font=font_regular, fill=text_color)
    draw.rectangle((410, 155, 870, 180), fill=bar_bg_color)
    if voice_progress > 0:
        draw.rectangle((410, 155, 410 + (460 * voice_progress), 180), fill=voice_xp_color)
    xp_text_voice = f"{voice_xp} / {voice_xp_next} XP"
    xp_text_voice_width = draw.textlength(xp_text_voice, font=font_small)
    draw.text((640 - (xp_text_voice_width / 2), 158), xp_text_voice, font=font_small, fill=text_color)

    # --- إضافة صورة المستخدم ---
    try:
        avatar_url = member.display_avatar.url
        response = requests.get(avatar_url, stream=True)
        response.raise_for_status()
        avatar_img = Image.open(response.raw).convert("RGBA").resize((180, 180))
        
        mask = Image.new('L', (180, 180), 0)
        draw_mask = ImageDraw.Draw(mask)
        draw_mask.ellipse((0, 0, 180, 180), fill=255)
        
        # لصق الصورة الرمزية على الصورة الرئيسية (وليس طبقة الرسم)
        base_img.paste(avatar_img, (30, 35), mask)
    except Exception as e:
        print(f"Could not load avatar: {e}")
        # رسم شكل بديل إذا فشل تحميل الصورة
        placeholder_draw = ImageDraw.Draw(base_img)
        placeholder_draw.rectangle((30, 35, 210, 215), fill=(88, 92, 99))

    # --- دمج الصورة المرسومة مع الخلفية ---
    final_img = Image.alpha_composite(base_img, draw_img)

    # --- حفظ الصورة في الذاكرة ---
    buffer = BytesIO()
    final_img.convert("RGB").save(buffer, format='PNG')
    buffer.seek(0)
    return buffer


if __name__ == "__main__":
    loop = asyncio.get_event_loop()
    if loop.is_running():
        loop.create_task(run_bot())
        loop.create_task(run_webserver())
    else:
        loop.create_task(run_bot())
        loop.create_task(run_webserver())
        loop.run_forever()
