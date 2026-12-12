import json
import os
import time
from threading import Thread
import discord
from discord import app_commands
from flask import Flask

# --- Render用のWebサーバー ---
app = Flask(__name__)

@app.route("/")
def home():
    return "Bot2 (HR, Points, Duty & Split Rank Check) is alive!"

def run_web():
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)

def keep_alive():
    t = Thread(target=run_web)
    t.daemon = True
    t.start()

# --- Discord Bot 設定 ---
intents = discord.Intents.default()
client = discord.Client(intents=intents)
tree = app_commands.CommandTree(client)

# データ保存用ファイル
POINTS_FILE = "points.json"
RANKS_FILE = "ranks.json"
DUTY_FILE = "duty.json"
CONFIG_FILE = "hr_config.json"

# 初期の階級基準（ポイント と 必要活動時間[時間]）
DEFAULT_RANKS = {
    "二等陸士": {"points": 3, "hours": 5.0},
    "一等陸士": {"points": 5, "hours": 10.0},
    "陸士長": {"points": 6, "hours": 15.0},
    "三等陸曹": {"points": 10, "hours": 20.0},
    "二等陸曹": {"points": 15, "hours": 25.0},
    "一等陸曹": {"points": 20, "hours": 35.0},
    "陸曹長": {"points": 23, "hours": 50.0},
    "幹部候補生": {"points": 30, "hours": 60.0},
}


def load_json(filepath: str, default_value: dict) -> dict:
    if os.path.exists(filepath):
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception:
            pass
    return default_value.copy()


def save_json(filepath: str, data: dict):
    try:
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"保存エラー ({filepath}): {e}")


points_data = load_json(POINTS_FILE, {})
ranks_data = load_json(RANKS_FILE, DEFAULT_RANKS)
# duty_data 構造: { uid: {"name": 表示名, "total_minutes": 累計分, "active_start": 開始UNIX秒 or None} }
duty_data = load_json(DUTY_FILE, {})
# config_data 構造: { "point_giver_role_id": int or None }
config_data = load_json(CONFIG_FILE, {"point_giver_role_id": None})


def is_admin(interaction: discord.Interaction) -> bool:
    return interaction.user.guild_permissions.administrator if interaction.guild else False


def can_give_points(interaction: discord.Interaction) -> bool:
    """管理者、または指定された担当ロール保持者か判定"""
    if is_admin(interaction):
        return True
    role_id = config_data.get("point_giver_role_id")
    if role_id and isinstance(interaction.user, discord.Member):
        return any(r.id == int(role_id) for r in interaction.user.roles)
    return False


def format_minutes(total_minutes: int) -> str:
    """分を「〇時間〇分」の表記に変換"""
    total_minutes = max(0, int(total_minutes))
    hours = total_minutes // 60
    mins = total_minutes % 60
    return f"{hours}時間{mins}分"


def get_rank_req(val) -> tuple[int, float]:
    """古い形式（数値のみ）と新形式（dict）の両方に対応"""
    if isinstance(val, dict):
        return int(val.get("points", 0)), float(val.get("hours", 0.0))
    return int(val), 0.0


# ==========================================
# 1. ポイント管理（/point_*）
# ==========================================
@tree.command(name="point_role_set", description="【管理者のみ】ポイントを付与・活動修正できる担当ロールを設定します")
@app_commands.describe(role="担当権限を与えるロール")
async def point_role_set(interaction: discord.Interaction, role: discord.Role):
    if not is_admin(interaction):
        await interaction.response.send_message("⛔ この設定を行えるのはサーバーの管理者だけです。", ephemeral=True)
        return

    config_data["point_giver_role_id"] = role.id
    save_json(CONFIG_FILE, config_data)
    await interaction.response.send_message(
        f"✅ 担当ロールを **{role.mention}** に設定しました！（このロールを持つ隊員と管理者が `/point_add` や `/duty_adjust` を使用できます）",
        ephemeral=True,
    )


@tree.command(name="point_add", description="【担当ロール・管理者】隊員にポイントを付与・減算します")
@app_commands.describe(
    member="対象の隊員",
    amount="増減するポイント数（例：1、減らす場合は -1）",
    reason="理由（例：定例訓練参加、任務達成など）",
)
async def point_add(
    interaction: discord.Interaction,
    member: discord.Member,
    amount: int,
    reason: str = "訓練・任務功績",
):
    if not can_give_points(interaction):
        await interaction.response.send_message(
            "⛔ ポイントを操作する権限（指定ロールまたは管理者権限）がありません。",
            ephemeral=True,
        )
        return

    uid = str(member.id)
    if uid not in points_data:
        points_data[uid] = {"name": member.display_name, "points": 0}

    points_data[uid]["name"] = member.display_name
    points_data[uid]["points"] += amount
    total = points_data[uid]["points"]
    save_json(POINTS_FILE, points_data)

    sign = "+" if amount >= 0 else ""
    embed = discord.Embed(
        title="🎖️ 功績ポイント更新",
        description=(
            f"**対象隊員：** {member.mention}\n"
            f"**変動：** `{sign}{amount} pt`（理由：{reason}）\n"
            f"**現在の合計ポイント：** **{total} pt**"
        ),
        color=discord.Color.blue() if amount >= 0 else discord.Color.orange(),
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


@tree.command(name="point_check", description="隊員の現在のポイントを確認します")
@app_commands.describe(member="確認したい隊員（空欄なら自分のポイントを表示）")
async def point_check(interaction: discord.Interaction, member: discord.Member | None = None):
    target = member or interaction.user
    uid = str(target.id)
    record = points_data.get(uid)
    total = record["points"] if record else 0

    embed = discord.Embed(
        title="📊 隊員ポイント照会",
        description=f"**{target.display_name}** 隊員の現在保有ポイント：**{total} pt**",
        color=discord.Color.teal(),
    )
    await interaction.response.send_message(embed=embed)


@tree.command(name="point_ranking", description="部隊内のポイントランキングを表示します")
async def point_ranking(interaction: discord.Interaction):
    if not points_data:
        await interaction.response.send_message("まだポイント記録がありません。", ephemeral=True)
        return

    sorted_members = sorted(points_data.values(), key=lambda x: x["points"], reverse=True)
    lines = []
    medals = ["🥇", "🥈", "🥉"]
    for idx, info in enumerate(sorted_members[:10]):
        prefix = medals[idx] if idx < 3 else f"**{idx + 1}位.**"
        lines.append(f"{prefix} **{info['name']}** — `{info['points']} pt`")

    embed = discord.Embed(
        title="🏆 陸上総隊 功績ポイントランキング（上位10名）",
        description="\n".join(lines),
        color=discord.Color.gold(),
    )
    await interaction.response.send_message(embed=embed)


@tree.command(name="point_backup", description="【管理者のみ】全隊員のポイントと活動時間をバックアップ出力します")
async def point_backup(interaction: discord.Interaction):
    if not is_admin(interaction):
        await interaction.response.send_message("⛔ バックアップ出力できるのはサーバーの管理者だけです。", ephemeral=True)
        return

    all_uids = set(points_data.keys()) | set(duty_data.keys())
    if not all_uids:
        await interaction.response.send_message("現在保存されているデータはありません。", ephemeral=True)
        return

    lines = []
    for uid in all_uids:
        p_info = points_data.get(uid, {})
        d_info = duty_data.get(uid, {})
        name = p_info.get("name") or d_info.get("name") or "不明"
        pts = p_info.get("points", 0)
        mins = d_info.get("total_minutes", 0)
        lines.append(f"{name} (ID:{uid}): {pts} pt / {format_minutes(mins)} ({mins}分)")

    text = "\n".join(lines)
    await interaction.response.send_message(
        f"💾 **現在の隊員データバックアップ：**\n```text\n{text}\n```",
        ephemeral=True,
    )


# ==========================================
# 2. 活動記録（打刻パネル・/duty_*）
# ==========================================
class DutyPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="🟢 活動開始", style=discord.ButtonStyle.success, custom_id="duty_start_btn")
    async def duty_start(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        uid = str(interaction.user.id)
        name = interaction.user.display_name

        if uid not in duty_data:
            duty_data[uid] = {"name": name, "total_minutes": 0, "active_start": None}

        duty_data[uid]["name"] = name

        if duty_data[uid].get("active_start") is not None:
            start_ts = int(duty_data[uid]["active_start"])
            elapsed_min = int((time.time() - start_ts) // 60)
            await interaction.followup.send(
                f"⚠️ すでに活動記録を開始しています（現在の経過：**{format_minutes(elapsed_min)}**）。\n終了する場合は「🔴 活動終了」を押してください。",
                ephemeral=True,
            )
            return

        duty_data[uid]["active_start"] = time.time()
        save_json(DUTY_FILE, duty_data)

        await interaction.followup.send(
            f"🟢 **{name}** 隊員の活動記録を開始しました！\n活動が終わったら必ず「🔴 活動終了」ボタンを押してください。",
            ephemeral=True,
        )

    @discord.ui.button(label="🔴 活動終了", style=discord.ButtonStyle.danger, custom_id="duty_end_btn")
    async def duty_end(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        uid = str(interaction.user.id)
        name = interaction.user.display_name
        record = duty_data.get(uid)

        if not record or record.get("active_start") is None:
            await interaction.followup.send(
                "⚠️ 活動開始の記録がありません。先に「🟢 活動開始」を押してください。",
                ephemeral=True,
            )
            return

        start_ts = record["active_start"]
        now_ts = time.time()
        session_minutes = max(1, int((now_ts - start_ts) // 60))

        record["name"] = name
        record["total_minutes"] = record.get("total_minutes", 0) + session_minutes
        record["active_start"] = None
        save_json(DUTY_FILE, duty_data)

        total_str = format_minutes(record["total_minutes"])
        await interaction.followup.send(
            f"🔴 活動を終了し、記録を保存しました！\n"
            f"⏱️ **今回の活動時間：** `{format_minutes(session_minutes)}`\n"
            f"📊 **累計活動時間：** **{total_str}**",
            ephemeral=True,
        )


@tree.command(name="duty_panel", description="【管理者のみ】活動記録の開始・終了ボタンパネルを設置します")
async def duty_panel(interaction: discord.Interaction):
    if not is_admin(interaction):
        await interaction.response.send_message("⛔ パネルを設置できるのはサーバーの管理者だけです。", ephemeral=True)
        return

    embed = discord.Embed(
        title="⏱️ 陸上総隊 活動時間記録（勤務打刻）",
        description=(
            "訓練・任務・基地警備などの活動を行う際は、以下のボタンで記録してください。\n\n"
            "🟢 **活動開始**：活動をはじめるときに押します\n"
            "🔴 **活動終了**：活動を終えるときに押します（時間が自動加算されます）\n\n"
            "※ 終了ボタンの押し忘れには注意してください。"
        ),
        color=discord.Color.green(),
    )
    await interaction.response.send_message(embed=embed, view=DutyPanelView())


@tree.command(name="duty_check", description="隊員の累計活動時間と現在の勤務状況を確認します")
@app_commands.describe(member="確認したい隊員（空欄なら自分の記録を表示）")
async def duty_check(interaction: discord.Interaction, member: discord.Member | None = None):
    target = member or interaction.user
    uid = str(target.id)
    record = duty_data.get(uid)

    total_mins = record.get("total_minutes", 0) if record else 0
    active_start = record.get("active_start") if record else None

    if active_start is not None:
        current_session = int((time.time() - active_start) // 60)
        status_text = f"🟢 **現在活動中**（経過：{format_minutes(current_session)}）"
    else:
        status_text = "⚪ 待機中（未打刻）"

    embed = discord.Embed(
        title=f"⏱️ 活動記録照会 — {target.display_name}",
        description=(
            f"**現在の状態：** {status_text}\n"
            f"**累計活動時間：** **{format_minutes(total_mins)}**（`{total_mins}分`）"
        ),
        color=discord.Color.blue(),
    )
    await interaction.response.send_message(embed=embed)


@tree.command(name="duty_adjust", description="【担当ロール・管理者】押し忘れ等のため活動時間を修正・強制終了します")
@app_commands.describe(
    member="対象の隊員",
    minutes="増減する時間（分単位。例：60 で+1時間、-120 で2時間削除、0 なら強制リセットのみ）",
    force_stop="現在「活動中」のまま放置されている状態を強制終了させるか（Trueでリセット）",
)
async def duty_adjust(
    interaction: discord.Interaction,
    member: discord.Member,
    minutes: int,
    force_stop: bool = False,
):
    if not can_give_points(interaction):
        await interaction.response.send_message(
            "⛔ 活動記録を修正する権限（指定ロールまたは管理者権限）がありません。",
            ephemeral=True,
        )
        return

    uid = str(member.id)
    if uid not in duty_data:
        duty_data[uid] = {"name": member.display_name, "total_minutes": 0, "active_start": None}

    duty_data[uid]["name"] = member.display_name
    new_total = max(0, duty_data[uid].get("total_minutes", 0) + minutes)
    duty_data[uid]["total_minutes"] = new_total

    reset_msg = ""
    if force_stop and duty_data[uid].get("active_start") is not None:
        duty_data[uid]["active_start"] = None
        reset_msg = "\n🔄 放置されていた「活動中」ステータスを強制終了しました。"

    save_json(DUTY_FILE, duty_data)

    sign = "+" if minutes >= 0 else ""
    await interaction.response.send_message(
        f"✅ **{member.display_name}** 隊員の活動記録を修正しました。\n"
        f"変動：`{sign}{minutes}分` → **修正後の累計：{format_minutes(new_total)}**{reset_msg}",
        ephemeral=True,
    )


# ==========================================
# 3. 階級・昇任判定（ポイント用・時間用で別々）
# ==========================================
@tree.command(name="rank_point_check", description="保有ポイントから昇任基準と次の目標までの必要ポイントを表示します")
@app_commands.describe(member="確認したい隊員（空欄なら自分の状況を表示）")
async def rank_point_check(interaction: discord.Interaction, member: discord.Member | None = None):
    target = member or interaction.user
    uid = str(target.id)

    p_rec = points_data.get(uid)
    current_pt = p_rec["points"] if p_rec else 0

    if not ranks_data:
        await interaction.response.send_message(
            "⚠️ まだ階級基準が設定されていません。管理者が `/rank_set` で設定してください。",
            ephemeral=True,
        )
        return

    sorted_ranks = sorted(ranks_data.items(), key=lambda x: get_rank_req(x[1])[0])

    current_rank_name = "未到達（新隊員）"
    next_rank_name = None
    next_req_pt = 0

    for r_name, raw_req in sorted_ranks:
        req_pt, _ = get_rank_req(raw_req)
        if current_pt >= req_pt:
            current_rank_name = r_name
        else:
            next_rank_name = r_name
            next_req_pt = req_pt
            break

    if next_rank_name is not None:
        rem_pt = max(0, next_req_pt - current_pt)
        next_info = (
            f"🎯 **次の目標階級：** **{next_rank_name}**（基準 `{next_req_pt} pt`）\n"
            f"⏳ **ポイント条件：** あと **{rem_pt} pt**"
        )
    else:
        next_info = "👑 **すべてのポイント基準を満たしています！**"

    point_lines = []
    for r_name, raw_req in sorted_ranks:
        req_pt, _ = get_rank_req(raw_req)
        pt_mark = "✅" if current_pt >= req_pt else "🔒"
        point_lines.append(f"{pt_mark} **{r_name}**：`{req_pt} pt`")

    embed = discord.Embed(
        title=f"💰 昇任判定（ポイント）— {target.display_name}",
        description=(
            f"🏅 **基準達成階級：** **{current_rank_name}**\n"
            f"💰 **保有ポイント：** **{current_pt} pt**\n\n"
            f"{next_info}"
        ),
        color=discord.Color.gold(),
    )
    embed.add_field(name="📋 昇任基準一覧（ポイント）", value="\n".join(point_lines), inline=False)
    await interaction.response.send_message(embed=embed)


@tree.command(name="rank_time_check", description="累計活動時間から昇任基準と次の目標までの必要時間を表示します")
@app_commands.describe(member="確認したい隊員（空欄なら自分の状況を表示）")
async def rank_time_check(interaction: discord.Interaction, member: discord.Member | None = None):
    target = member or interaction.user
    uid = str(target.id)

    d_rec = duty_data.get(uid)
    current_mins = d_rec.get("total_minutes", 0) if d_rec else 0
    current_hours = current_mins / 60.0

    if not ranks_data:
        await interaction.response.send_message(
            "⚠️ まだ階級基準が設定されていません。管理者が `/rank_set` で設定してください。",
            ephemeral=True,
        )
        return

    sorted_ranks = sorted(ranks_data.items(), key=lambda x: get_rank_req(x[1])[1])

    current_rank_name = "未到達（新隊員）"
    next_rank_name = None
    next_req_hours = 0.0

    for r_name, raw_req in sorted_ranks:
        _, req_hours = get_rank_req(raw_req)
        if current_hours >= req_hours:
            current_rank_name = r_name
        else:
            next_rank_name = r_name
            next_req_hours = req_hours
            break

    if next_rank_name is not None:
        rem_mins = max(0, int(round(next_req_hours * 60)) - current_mins)
        next_info = (
            f"🎯 **次の目標階級：** **{next_rank_name}**（基準 `{next_req_hours}時間`）\n"
            f"⏳ **活動時間条件：** あと **{format_minutes(rem_mins)}**"
        )
    else:
        next_info = "👑 **すべての活動時間基準を満たしています！**"

    hour_lines = []
    for r_name, raw_req in sorted_ranks:
        _, req_hours = get_rank_req(raw_req)
        hr_mark = "✅" if current_hours >= req_hours else "🔒"
        hour_lines.append(f"{hr_mark} **{r_name}**：`{req_hours}時間`")

    embed = discord.Embed(
        title=f"⏱️ 昇任判定（活動時間）— {target.display_name}",
        description=(
            f"🏅 **基準達成階級：** **{current_rank_name}**\n"
            f"⏱️ **累計活動時間：** **{format_minutes(current_mins)}**\n\n"
            f"{next_info}"
        ),
        color=discord.Color.blue(),
    )
    embed.add_field(name="📋 昇任基準一覧（活動時間）", value="\n".join(hour_lines), inline=False)
    await interaction.response.send_message(embed=embed)


@tree.command(name="rank_set", description="【管理者のみ】階級ごとの昇任条件（必要ポイント＆必要活動時間）を設定します")
@app_commands.describe(
    rank_name="階級名（例：三等陸曹）",
    required_points="必要な累計ポイント数（例：10）",
    required_hours="必要な累計活動時間（時間単位・小数可。例：20 または 2.5）",
)
async def rank_set(
    interaction: discord.Interaction,
    rank_name: str,
    required_points: int,
    required_hours: float = 0.0,
):
    if not is_admin(interaction):
        await interaction.response.send_message("⛔ 階級基準を設定できるのはサーバーの管理者だけです。", ephemeral=True)
        return

    ranks_data[rank_name] = {"points": required_points, "hours": required_hours}
    save_json(RANKS_FILE, ranks_data)
    await interaction.response.send_message(
        f"✅ 階級基準を設定しました：**{rank_name}** ＝ **`{required_points} pt` ＆ `{required_hours}時間`**",
        ephemeral=True,
    )


@tree.command(name="rank_delete", description="【管理者のみ】設定済みの階級基準を削除します")
@app_commands.describe(rank_name="削除したい階級名")
async def rank_delete(interaction: discord.Interaction, rank_name: str):
    if not is_admin(interaction):
        await interaction.response.send_message("⛔ 階級基準を削除できるのはサーバーの管理者だけです。", ephemeral=True)
        return

    if rank_name not in ranks_data:
        await interaction.response.send_message(f"⚠️ 「{rank_name}」という階級は登録されていません。", ephemeral=True)
        return

    del ranks_data[rank_name]
    save_json(RANKS_FILE, ranks_data)
    await interaction.response.send_message(f"🗑️ 階級基準から **「{rank_name}」** を削除しました。", ephemeral=True)


# ==========================================
# 4. 昇任辞令・ロール付け替え（/promote）
# ==========================================
@tree.command(name="promote", description="【管理者のみ】階級ロールを付け替え、公式辞令を発令します")
@app_commands.describe(
    member="昇任対象の隊員",
    new_role="新しく付与する階級ロール",
    old_role="外す旧階級ロール（任意）",
    reason="昇任理由（例：規定ポイントおよび活動時間達成のため）",
)
async def promote(
    interaction: discord.Interaction,
    member: discord.Member,
    new_role: discord.Role,
    old_role: discord.Role | None = None,
    reason: str = "規定功績および活動実績達成のため",
):
    if not is_admin(interaction):
        await interaction.response.send_message("⛔ 辞令を発令できるのはサーバーの管理者だけです。", ephemeral=True)
        return

    await interaction.response.defer()

    try:
        if old_role and old_role in member.roles:
            await member.remove_roles(old_role, reason=f"昇任辞令による階級変更（発令者: {interaction.user.display_name}）")
        await member.add_roles(new_role, reason=f"昇任辞令による階級付与（発令者: {interaction.user.display_name}）")
    except discord.Forbidden:
        await interaction.followup.send(
            "⚠️ ロールの変更に失敗しました。サーバー設定の「ロール」で、このBotのロールを付与したい階級ロールより**上の位置**に移動してください。",
            ephemeral=True,
        )
        return

    embed = discord.Embed(
        title="📜 陸上総隊 人事発令（昇任辞令）",
        description=(
            f"**{member.mention}** 隊員を\n"
            f"**{new_role.mention}** に任ずる。\n\n"
            f"📌 **発令理由：** {reason}\n"
            f"✍️ **発令者：** {interaction.user.display_name}"
        ),
        color=discord.Color.gold(),
    )
    await interaction.followup.send(embed=embed)


# ==========================================
# 5. 起動イベント
# ==========================================
@client.event
async def on_ready():
    client.add_view(DutyPanelView())
    await tree.sync()
    print(f"Bot2 (人事・活動記録Bot) ログイン完了: {client.user}")


if __name__ == "__main__":
    keep_alive()
    token = os.environ["DISCORD_TOKEN"]
    client.run(token)
