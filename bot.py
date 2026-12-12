import json
import os
from threading import Thread
import discord
from discord import app_commands
from flask import Flask

# --- Render用のWebサーバー ---
app = Flask(__name__)

@app.route("/")
def home():
    return "Bot2 (Rank Check Split) is alive!"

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
duty_data = load_json(DUTY_FILE, {})


def is_admin(interaction: discord.Interaction) -> bool:
    return interaction.user.guild_permissions.administrator if interaction.guild else False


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
# 1. ポイント用の昇任判定（/rank_point_check）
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


# ==========================================
# 2. 活動時間用の昇任判定（/rank_time_check）
# ==========================================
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


# ==========================================
# 3. 階級基準の設定・削除（/rank_set, /rank_delete）
# ==========================================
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
# 4. 起動イベント
# ==========================================
@client.event
async def on_ready():
    await tree.sync()
    print(f"Bot2 ログイン完了: {client.user}")


if __name__ == "__main__":
    keep_alive()
    token = os.environ["DISCORD_TOKEN"]
    client.run(token)
