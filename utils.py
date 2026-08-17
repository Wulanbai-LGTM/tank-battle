# -*- coding: utf-8 -*-
"""
utils.py —— 音效合成 / 字体 / 描边文字 / 粒子系统 / 碰撞辅助
所有音效均为纯代码合成（array 模块生成 PCM，零外部依赖），符合第八章规范。
"""
import math, random, os
from array import array
import pygame

# ==================== 音频合成 ====================
SR = 22050                  # 采样率
AUDIO_OK = False            # 音频可用标志（无声卡/初始化失败时优雅降级）
SOUNDS = {}                 # 音效名 -> Sound
CHANNELS = []               # 4条独立通道：0抢占 1叠加 2独占 3循环氛围

def _pcm(dur, fn, decay=8.0, vol=0.3, atk=0.005):
    """生成一段 PCM 采样：fn(t) 返回 [-1,1] 波形；
    叠加 5ms 起音 + 指数衰减包络；峰值振幅归一化至 vol=0.3（第八章音量标准）。"""
    n = int(SR * dur)
    buf = array('h')                 # int16 有符号采样缓冲
    for i in range(n):
        t = i / SR
        w = fn(t)
        env = min(1.0, t / atk) * math.exp(-t * decay)   # 包络：快速起音→自然衰减
        buf.append(int(max(-1.0, min(1.0, w)) * env * vol * 32767))
    return buf

def _join(*parts):
    """拼接多段 PCM 为一个 Sound（用于音阶/琶音/连响）。"""
    out = array('h')
    for p in parts:
        out.extend(p)
    return pygame.mixer.Sound(buffer=out.tobytes())

def _sq(f0, f1=0.0):
    """方波发生器（f0→f1 线性扫频）：方波=sign(sin)，谐波丰富、穿透力强（射击/警报）。"""
    def fn(t):
        return math.copysign(1.0, math.sin(2 * math.pi * (f0 * t + 0.5 * (f1 - f0) * t * t / max(t, 1e-9) * 1.0)))
    return fn

def _saw(f):
    """锯齿波发生器：80Hz 低频锯齿（命中闷响）。"""
    def fn(t):
        return 2.0 * ((f * t) % 1.0) - 1.0
    return fn

def _sine(f):
    """正弦波发生器（音阶/琶音/滴答，音色纯净）。"""
    def fn(t):
        return math.sin(2 * math.pi * f * t)
    return fn

def _noise(t):
    """白噪声（爆炸包络主体）。"""
    return random.uniform(-1.0, 1.0)

# --- 各音效工厂（情感化，见第八章）---
def make_shot_sound():       # 射击：300Hz方波 0.08s（略带扫频更清脆）
    return _join(_pcm(0.08, _sq(320, 220), decay=14.0))

def make_hit_sound():        # 命中：80Hz锯齿波 0.15s 强衰减
    return _join(_pcm(0.15, _saw(80), decay=16.0))

def make_explosion_sound():  # 爆炸：白噪音包络 0.3s
    return _join(_pcm(0.30, _noise, decay=9.0))

def make_pickup_sound():     # 道具拾取：880→1320 双音
    return _join(_pcm(0.06, _sine(880), decay=12.0), _pcm(0.09, _sine(1320), decay=12.0))

def make_alarm_sound():      # 基地警报：660Hz 方波 三连响
    pulse = _pcm(0.09, _sq(660), decay=10.0)
    gap = _pcm(0.06, lambda t: 0.0, decay=1.0)
    return _join(pulse, gap, pulse, gap, pulse)

def make_tick_sound():       # 倒计时滴答：1000Hz 短促
    return _join(_pcm(0.05, _sine(1000), decay=20.0))

def make_wave_sound():       # 新波次：300Hz 长"嗡" 0.3s
    return _join(_pcm(0.30, _sq(300), decay=5.0))

def make_levelup_sound():    # 升级：C5-E5-G5 上升音阶
    return _join(_pcm(0.13, _sine(523.25), decay=6.0),
                 _pcm(0.13, _sine(659.25), decay=6.0),
                 _pcm(0.16, _sine(783.99), decay=6.0))

def make_victory_sound():    # 胜利：C-E-G-C 上行琶音
    return _join(_pcm(0.16, _sine(261.63), decay=5.0),
                 _pcm(0.16, _sine(329.63), decay=5.0),
                 _pcm(0.16, _sine(392.00), decay=5.0),
                 _pcm(0.28, _sine(523.25), decay=5.0))

def make_defeat_sound():     # 失败：C-Ab-F-C 小调下行琶音
    return _join(_pcm(0.24, _sine(261.63), decay=5.0),
                 _pcm(0.24, _sine(207.65), decay=5.0),
                 _pcm(0.24, _sine(174.61), decay=5.0),
                 _pcm(0.34, _sine(130.81), decay=5.0))

def make_ambient_sound():    # 章节氛围：低沉嗡鸣（循环）
    return _join(_pcm(1.0, _sine(90), decay=0.5, vol=0.12))

def make_bounce_sound():       # 镜面墙反弹：1400→1050Hz 短促清脆"叮"
    return _join(_pcm(0.06, _sine(1400), decay=14.0), _pcm(0.05, _sine(1050), decay=12.0))

def _sweep_down():
    """1200→250Hz 线性下滑波形函数（冰霜席卷感）。"""
    def fn(t):
        f = 1200 - (1200 - 250) * min(1.0, t / 0.45)
        return math.sin(2 * math.pi * f * t)
    return fn

def make_freeze_sound():       # 冰冻全场：高频下滑音
    return _join(_pcm(0.45, _sweep_down(), decay=2.5))

def init_sounds():
    """初始化 mixer 与 4 条通道；任何失败都优雅降级为静音。"""
    global AUDIO_OK, SOUNDS, CHANNELS
    try:
        if not pygame.mixer.get_init():
            pygame.mixer.init(SR, -16, 1, 512)
        pygame.mixer.set_reserved(4)
        CHANNELS = [pygame.mixer.Channel(i) for i in range(4)]
        for ch in CHANNELS:
            ch.set_volume(0.5)                      # 全局主音量 0.5
        SOUNDS = {
            "shot": make_shot_sound(),
            "hit": make_hit_sound(),
            "explosion": make_explosion_sound(),
            "pickup": make_pickup_sound(),
            "alarm": make_alarm_sound(),
            "tick": make_tick_sound(),
            "wave": make_wave_sound(),
            "levelup": make_levelup_sound(),
            "victory": make_victory_sound(),
            "defeat": make_defeat_sound(),
            "ambient": make_ambient_sound(),
            "bounce": make_bounce_sound(),
            "freeze": make_freeze_sound(),
        }
        AUDIO_OK = True
    except Exception as e:
        AUDIO_OK = False
        print("[audio] 音频初始化失败，游戏将静音运行:", e)

def play(name, channel=0, preempt=True, loops=0):
    """播放音效（第八章·4条独立音频通道）。
    channel 0=抢占式(射击) 1=允许叠加(命中/爆炸/音乐) 2=独占(警报/道具/提示) 3=循环氛围
    preempt=True 时先停掉该通道当前音效（抢占）；False 允许叠放。
    loops=-1 无限循环（章节氛围音）。音频不可用时静默返回。"""
    if not AUDIO_OK:
        return
    s = SOUNDS.get(name)
    if s is None:
        return
    c = CHANNELS[channel] if channel < len(CHANNELS) else None
    if c is None:
        return
    if preempt:
        c.stop()
    c.play(s, loops=loops)

# ==================== 字体 ====================
_FONT_DIRS = ["C:/Windows/Fonts", "C:/Windows/Fonts/"]
_FONT_PATHS = {
    "normal":  ["msyh.ttc", "msyhbd.ttc", "simhei.ttf", "simsun.ttc", "msyh.ttf"],
    "cartoon": ["STHUPO.TTF", "STXINGKA.TTF", "STCAIYUN.TTF", "msyh.ttc", "simhei.ttf"],
}
_font_cache = {}

def get_font(size, bold=False, kind="normal"):
    """获取中文字体（卡通字体用于标题/水印，雅黑兜底），带缓存。"""
    key = (size, bold, kind)
    if key in _font_cache:
        return _font_cache[key]
    font = None
    for d in _FONT_DIRS:
        for name in _FONT_PATHS.get(kind, _FONT_PATHS["normal"]):
            p = os.path.join(d, name)
            if os.path.exists(p):
                try:
                    font = pygame.font.Font(p, size)
                    break
                except Exception:
                    font = None
        if font:
            break
    if font is None:
        font = pygame.font.SysFont(["microsoftyahei", "simhei", "simsun"], size)
    if font is None:
        font = pygame.font.Font(None, size)
    font.set_bold(bold)
    _font_cache[key] = font
    return font

def draw_outlined_text(surf, text, size, color, pos=None, center=None,
                       outline=(0, 0, 0), kind="normal", bold=False, alpha=255):
    """描边文字：黑底白字风格，任何背景都清晰可辨。返回 rect。"""
    font = get_font(size, bold, kind)
    base = font.render(text, True, color)
    out = font.render(text, True, outline)
    if alpha < 255:
        base.set_alpha(alpha)
        out.set_alpha(alpha)
    r = base.get_rect()
    if center is not None:
        r.center = center
    elif pos is not None:
        r.topleft = pos
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            if dx or dy:
                surf.blit(out, r.move(dx, dy))      # 1px 描边：更清晰、低噪点
    surf.blit(base, r)
    return r

# ==================== 碰撞 / 几何辅助 ====================
def rect_overlaps(r1, r2):
    """矩形重叠检测（AABB）。"""
    return r1.colliderect(r2)

def angle_to(x1, y1, x2, y2):
    """两点连线角度（弧度，0=右，逆时针），用于瞄准与寻路。"""
    return math.atan2(y2 - y1, x2 - x1)

def snap8(angle):
    """把任意角度吸附到 8 方向（45° 步进），用于经典手感（猎手转向）。"""
    i = int(round(angle / (math.pi / 4))) % 8
    return i * (math.pi / 4)

def clamp(v, lo, hi):
    """数值钳位：v 限制在 [lo, hi] 区间（第十二章防呆）。"""
    return max(lo, min(hi, v))

# ==================== 粒子系统 ====================
class Particle:
    """通用粒子系统：火花 / 硝烟 / 光环 / 烟花碎片。
    统一属性：位置、速度、寿命、颜色、尺寸；支持阻力(drag)、重力(gravity)、生长(grow)。"""
    def __init__(self, x, y, vx, vy, life, color, size, kind="spark",
                 drag=0.985, gravity=0.0, grow=0.0):
        self.x, self.y = x, y            # 位置（逻辑画布坐标）
        self.vx, self.vy = vx, vy        # 速度 px/帧
        self.life = self.max_life = life # 剩余寿命（秒）
        self.color = color               # RGB 基色
        self.size = size                 # 当前尺寸
        self.kind = kind                 # spark 实心 / smoke 烟 / ring 光环 / confetti 彩屑
        self.drag = drag                 # 速度阻尼（火花衰减）
        self.gravity = gravity           # 重力加速度（烟上升为负值）
        self.grow = grow                 # 生长速度（光环扩散）
        self.base_size = size            # 初始尺寸（生长基准）

    def update(self, dt):
        """物理积分 + 寿命衰减；返回 False 表示应回收。"""
        self.x += self.vx * dt
        self.y += self.vy * dt
        self.vx *= self.drag
        self.vy = self.vy * self.drag + self.gravity * dt
        self.life -= dt
        self.size = self.base_size + self.grow * (1.0 - self.life / self.max_life)
        return self.life > 0

    def draw(self, surf):
        k = max(0.0, self.life / self.max_life)
        c = tuple(int(v * (0.35 + 0.65 * k)) for v in self.color)
        if self.kind == "smoke":            # 半透明上升烟
            s = pygame.Surface((int(self.size * 2), int(self.size * 2)), pygame.SRCALPHA)
            pygame.draw.circle(s, (*c, int(90 * k)), (int(self.size), int(self.size)), int(self.size * k))
            surf.blit(s, (int(self.x - self.size), int(self.y - self.size)))
        elif self.kind == "ring":           # 扩散光环
            s = pygame.Surface((int(self.size * 2.4), int(self.size * 2.4)), pygame.SRCALPHA)
            pygame.draw.circle(s, (*c, int(180 * k)), (int(self.size * 1.2), int(self.size * 1.2)),
                               int(self.size * k), max(1, int(2 * k)))
            surf.blit(s, (int(self.x - self.size * 1.2), int(self.y - self.size * 1.2)))
        elif self.kind == "confetti":       # 烟花彩屑（重力+旋转矩形）
            ang = self.life * 6
            s = pygame.Surface((6, 6), pygame.SRCALPHA)
            s.fill((*c, int(220 * k)))
            s2 = pygame.transform.rotate(s, ang)
            surf.blit(s2, (int(self.x - s2.get_width() / 2), int(self.y - s2.get_height() / 2)))
        else:                               # 火花：沿速度方向的短条
            pygame.draw.line(surf, c, (self.x, self.y),
                             (self.x - self.vx * 0.06, self.y - self.vy * 0.06), max(1, int(self.size * k)))

def burst_particles(x, y, colors, count, speed, life, kind="spark", gravity=0.0, size=2.0):
    """向四周均匀喷射粒子。"""
    ps = []
    for i in range(count):
        ang = random.uniform(0, math.tau)
        v = random.uniform(speed * 0.4, speed)
        ps.append(Particle(x, y, math.cos(ang) * v, math.sin(ang) * v,
                           random.uniform(life * 0.6, life), random.choice(colors),
                           random.uniform(size * 0.6, size), kind=kind, gravity=gravity))
    return ps

def explosion_particles(x, y):
    """坦克爆炸：橙红黄火花 + 硝烟。"""
    return (burst_particles(x, y, [(255, 150, 40), (255, 70, 30), (255, 230, 80)],
                            22, 3.2, 0.55, gravity=0.10, size=2.6)
            + burst_particles(x, y, [(120, 120, 125), (90, 90, 95)], 6, 1.0, 0.9, kind="smoke", size=10.0))

def brick_particles(x, y):
    """砖墙被击碎：土色碎屑。"""
    return burst_particles(x, y, [(176, 86, 62), (140, 60, 48), (200, 130, 90)], 10, 1.8, 0.4, gravity=0.25, size=2.0)

def gold_ring_particles(x, y):
    """升级金色光环：扩散环 + 上升金星。"""
    return ([Particle(x, y, 0, 0, 0.7, (255, 215, 0), 40, kind="ring", grow=90)]
            + burst_particles(x, y, [(255, 215, 0), (255, 240, 150)], 18, 2.2, 0.8, gravity=-0.05, size=2.2))

def fireworks_particles(x, y, color=None):
    """胜利烟花：高色彩饱和度碎屑，重力下落。"""
    if color is None:
        color = random.choice([(255, 80, 80), (80, 220, 255), (120, 255, 120), (255, 220, 80), (220, 140, 255)])
    return burst_particles(x, y, [color, (255, 255, 255)], 40, 3.4, 1.1, kind="confetti", gravity=0.16, size=2.4)

def spawn_particles(x, y):
    """敌方出生：青色闪光。"""
    return burst_particles(x, y, [(140, 230, 255), (200, 250, 255)], 8, 1.4, 0.4, size=2.0)
