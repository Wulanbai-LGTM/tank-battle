# -*- coding: utf-8 -*-
"""
main.py —— 坦克大战 V10.0 主程序
【架构】config(数值) + utils(工具) + main(逻辑)，三文件解耦。
【类】Game(状态机) / Map / Tank(PlayerTank, EnemyTank) / Bullet / Item / UI / Particle(utils)
【状态】MENU → PLAYING ⇄ PAUSED → DYING → GAMEOVER / VICTORY → (Space重开)
运行：python main.py
"""
import os, sys, math, random, time

# ---- 自带依赖目录（pylib），未安装 pygame 也能跑 ----
_LIBDIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pylib")
if os.path.isdir(_LIBDIR) and _LIBDIR not in sys.path:
    sys.path.insert(0, _LIBDIR)

import pygame
from config import *
from utils import (init_sounds, play, AUDIO_OK, get_font, draw_outlined_text,
                   clamp, angle_to, snap8, Particle,
                   burst_particles, explosion_particles, brick_particles,
                   gold_ring_particles, fireworks_particles, spawn_particles)

DT = 1.0 / FPS                        # 固定时间步（60FPS锁定）
_TANK_SEQ = [0]                       # 坦克全局序号（打破同速互顶死锁）

# 敌方型号规格（血量/体型/速度系数/射击间隔）
ENEMY_SPEC = {
    "scout":    {"hp": 1, "size": 18, "speed_m": SCOUT_SPEED_M, "cd": ENEMY_FIRE_CD["scout"], "ai": "scout"},
    "standard": {"hp": 1, "size": 24, "speed_m": 1.0,          "cd": ENEMY_FIRE_CD["standard"], "ai": "standard"},
    "heavy":    {"hp": HEAVY_HP, "size": 30, "speed_m": HEAVY_SPEED_M, "cd": ENEMY_FIRE_CD["heavy"], "ai": "heavy"},
}


# ==================== 地图（新迷宫版） ====================
class Map:
    """程序化迷宫地形：24×24 单位网格（单位=坦克大小24px），0空地 1铁墙 2砖墙 4基地 5镜面墙。
    迷宫格 3×3 单位展开：墙1单位厚(24px)、通道2单位宽(48px=两个坦克身位)；
    递归回溯生成（经典/对称/开放），生成后稀疏化30%墙体，50%墙体升级为镜面墙。"""
    def __init__(self, template=None):
        self.template = template or random.choice(MAP_TEMPLATES)
        self.name = self.template["name"]
        self.grid = self._generate(self.template)      # 迷宫骨架（全砖墙2）
        self._scatter_mirror_walls()                   # 50%砖墙→镜面墙，10%→铁墙
        self._place_base_and_zones()                   # 基地/围墙/出生区
        self.floor = self._make_floor()
        self.brick_tile = self._make_brick_tile()
        self.iron_tile = self._make_iron_tile()
        self.mirror_tile = self._make_mirror_tile()
        # 基地占据2×2单位（48×48），中心位于画布底部中央
        self.base_rect = pygame.Rect(11 * CELL, 22 * CELL, CELL * 2, CELL * 2)

    # ---------- 迷宫生成（3×3迷宫格：墙1单位厚，通道2单位宽=48px双身位） ----------
    def _generate(self, template):
        """递归回溯生成迷宫：MAZE_N×MAZE_N 逻辑格，每格展开为3×3单位。
        墙=每格顶行 + 左半格左列/右半格右列（1单位厚24px），通道=格内2×2区域（48px）。
        左右半的墙侧互为镜像 → 对称迷宫可直接镜像树边，结构天然对称。"""
        n = MAZE_N
        half = n // 2                    # 4：mx < 4 左半（墙在左缘），mx >= 4 右半（墙在右缘）
        kind = template.get("kind", "classic")
        grid = [[2] * GRID for _ in range(GRID)]       # 初始全砖墙
        for my in range(n):
            for mx in range(n):
                # 通道区：行3my+1..2；列 = 左半(3mx+1,3mx+2) / 右半(3mx,3mx+1)
                cols = (3 * mx + 1, 3 * mx + 2) if mx < half else (3 * mx, 3 * mx + 1)
                for ry in (3 * my + 1, 3 * my + 2):
                    for rx in cols:
                        grid[ry][rx] = 0
        # 基地保护区：门字墙/基地区域（迷宫格3-4列 × 6-7行）不参与迷宫树，
        # 树边永不穿过保护区 → 基地墙体不会覆盖树边导致断链（保护区自对称）
        visited = [[False] * n for _ in range(n)]
        for my in range(6, 8):
            for mx in range(3, 5):
                visited[my][mx] = True
        # 递归回溯打通迷宫：迷宫格坐标相邻步长1。
        # 打通 = 把两格交界处的墙单位（1单位厚）设为通道；对称迷宫只生成左半。
        limit_x = half - 1 if kind == "symmetry" else n - 1
        carves = []                      # 记录打通边（对称迷宫镜像用）
        stack = [(0, 0)]
        visited[0][0] = True
        while stack:
            cx, cy = stack[-1]
            dirs = [(1, 0), (0, 1), (-1, 0), (0, -1)]
            random.shuffle(dirs)
            moved = False
            for dx, dy in dirs:
                nx, ny = cx + dx, cy + dy
                if 0 <= nx <= limit_x and 0 <= ny < n and not visited[ny][nx]:
                    visited[ny][nx] = True
                    self._carve_edge(grid, cx, cy, nx, ny, half)
                    carves.append((cx, cy, nx, ny))
                    stack.append((nx, ny))
                    moved = True
                    break
            if not moved:
                stack.pop()
        if kind == "symmetry":
            # 镜像树边到右半（墙侧自动适配右半的右缘墙）
            for (cx, cy, nx, ny) in carves:
                self._carve_edge(grid, n - 1 - cx, cy, n - 1 - nx, ny, half)
        elif kind == "open":
            self._open_up(grid)                        # 开放变体：再随机打通25%墙
        # 稀疏化：随机打通30%内部墙体（降低密度，通道更宽）
        self._sparse_walls(grid)
        return grid

    @staticmethod
    def _carve_edge(grid, ax, ay, bx, by, half):
        """打通两个相邻迷宫格之间的墙单位（1单位厚）。
        水平边：左半打通右侧格左缘列，右半打通左侧格右缘列；跨轴处无墙（天然连通）。
        垂直边：统一打通下方格顶墙行；列段按所在半区取通道列。"""
        if ax != bx:                      # 水平边
            lo, hi = (min(ax, bx), max(ax, bx))
            if hi < half:
                col = 3 * hi              # 左半：右侧格左缘墙
            elif lo >= half:
                col = 3 * lo + 2          # 右半：左侧格右缘墙
            else:
                return                    # 跨轴（3-4）：两缘均为通道，天然连通
            for ry in (3 * ay + 1, 3 * ay + 2):
                grid[ry][col] = 0
        else:                             # 垂直边：下方格顶墙行
            row = 3 * max(ay, by)
            if ax < half:
                cols = (3 * ax + 1, 3 * ax + 2)
            else:
                cols = (3 * ax, 3 * ax + 1)
            for rx in cols:
                grid[row][rx] = 0

    def _sparse_walls(self, grid):
        """稀疏化：随机打通 SPARSE_CHANCE(30%) 的内部墙单位（跳过保护区与外圈），
        使墙体密度降低、空隙扩大（常形成3-4单位宽的开放区）。"""
        for y in range(1, GRID - 1):
            for x in range(1, GRID - 1):
                if 8 <= x <= 15 and 18 <= y <= 23:
                    continue                 # 基地保护区
                if grid[y][x] == 2 and random.random() < SPARSE_CHANCE:
                    grid[y][x] = 0

    def _open_up(self, grid):
        """开放变体：额外随机打通25%的内部墙单位（在稀疏化之前）。"""
        for y in range(1, GRID - 1):
            for x in range(1, GRID - 1):
                if 8 <= x <= 15 and 18 <= y <= 23:
                    continue                 # 保护区由 _place_base_and_zones 定义
                if grid[y][x] == 2 and random.random() < 0.25:
                    grid[y][x] = 0

    def _scatter_mirror_walls(self):
        """材质分配：50%砖墙→白灰镜面墙(5，不可摧毁+玩家子弹反弹)；10%→铁墙(1)加固。
        地图外圈（边缘）也参与分配——边缘即镜面墙，符合"地图边缘可视为镜面墙"。
        对称迷宫：左右位置使用同一随机结果，保持结构+材质全对称。"""
        symmetric = self.template.get("kind", "classic") == "symmetry"
        half = GRID // 2 if symmetric else GRID
        for cy in range(GRID):
            for cx in range(half):
                v = self.grid[cy][cx]
                if v == 2:
                    r = random.random()
                    if r < MIRROR_CHANCE:
                        self.grid[cy][cx] = MIRROR_WALL
                    elif r < MIRROR_CHANCE + MAZE_IRON_CHANCE:
                        self.grid[cy][cx] = 1
                if symmetric:
                    self.grid[cy][GRID - 1 - cx] = self.grid[cy][cx]

    def _place_base_and_zones(self):
        """布置基地（2×2单位）与门字形铁墙；清空3个出生点与玩家出生区。
        顺序：保护区清空 → 基地 → 门前走廊 → 玩家区（无条件）→ 门字墙（最后，覆盖保证门形）。"""
        # 基地保护区（迷宫格3-4 × 6-7）整体清空为通道
        for y in range(18, 24):
            for x in range(8, 16):
                self.grid[y][x] = 0
        # 基地实体 2×2 单位（48×48，中心位于画布底部中央）
        for y in (22, 23):
            for x in (11, 12):
                self.grid[y][x] = 4
        # 强制打通基地门前走廊与迷宫主干的连接（3行×6列开阔区，
        # 确保玩家出生区/门入口永远不会被迷宫墙封成孤岛）
        for y in range(17, 20):
            for x in range(9, 15):
                self.grid[y][x] = 0
        # 清空玩家出生区（门内 2×2 区域 y20-21，无条件清空；y22 以下为基地，不覆盖）
        for y in range(20, 22):
            for x in range(9, 15):
                self.grid[y][x] = 0
        # 门字形铁墙（1单位厚）：左柱/右柱/顶梁，门朝上（x11-12开口）——最后放置
        for y in range(20, 24):
            for x in (9, 10, 13, 14):
                self.grid[y][x] = 1
        # 封底墙：游戏最底行全部封为铁墙，防止坦克进入底部盲区（基地与门柱保持原样）
        for x in range(GRID):
            if self.grid[GRID - 1][x] not in (1, 4):
                self.grid[GRID - 1][x] = 1
        # 封右墙：最右列全部封为铁墙
        for y in range(GRID):
            if self.grid[y][GRID - 1] not in (1, 4):
                self.grid[y][GRID - 1] = 1
        # 封左墙/顶墙：与右/底一致全部封为铁墙（砖墙会被子弹炸开，必须整体铁封）
        for y in range(GRID):
            if self.grid[y][0] not in (1, 4):
                self.grid[y][0] = 1
        for x in range(GRID):
            if self.grid[0][x] not in (1, 4):
                self.grid[0][x] = 1
        # 清空3个敌方出生点：竖直走廊（y1-5，跳过第0行边界墙）确保连入迷宫主干
        # 居中出生点(11)的走廊取对称范围 x10-13，保证对称迷宫左右全等
        for (sx, sy) in SPAWN_POINTS:
            x0, x1 = (10, 13) if sx == 11 else (sx - 1, sx + 1)
            for y in range(1, 6):
                for x in range(x0, x1 + 1):
                    self.grid[y][x] = 0

    def _make_floor(self):
        """地板底图：暗色+细网格+中央"浪尖儿"卡通字水印。"""
        s = pygame.Surface((LOGICAL_W, LOGICAL_H))
        s.fill(C_FLOOR)
        for y in range(0, LOGICAL_H, CELL):
            pygame.draw.line(s, C_FLOOR_DK, (0, y), (LOGICAL_W, y))
        for x in range(0, LOGICAL_W, CELL):
            pygame.draw.line(s, C_FLOOR_DK, (x, 0), (x, LOGICAL_H))
        try:
            wm = get_font(96, False, "cartoon").render("浪尖儿", True, (255, 255, 255))
            wm.set_alpha(26)
            s.blit(wm, wm.get_rect(center=(LOGICAL_W // 2, 350)))
        except Exception:
            pass
        return s

    def _make_brick_tile(self):
        """砖墙瓦片：红砖错缝 + 灰浆线。"""
        s = pygame.Surface((CELL, CELL))
        s.fill(C_BRICK_DK)
        for r in range(3):
            off = 0 if r % 2 == 0 else CELL // 4
            for c in range(3):
                x = c * (CELL // 3) + off
                if x + CELL // 3 > CELL:
                    continue
                pygame.draw.rect(s, C_BRICK, (x + 1, r * (CELL // 3) + 1, CELL // 3 - 2, CELL // 3 - 2))
        return s

    def _make_iron_tile(self):
        """铁墙瓦片：钢灰 + 铆钉。"""
        s = pygame.Surface((CELL, CELL))
        s.fill(C_IRON)
        pygame.draw.rect(s, (150, 156, 166), (3, 3, CELL - 6, CELL - 6), 2)
        for p in [(8, 8), (CELL - 9, 8), (8, CELL - 9), (CELL - 9, CELL - 9)]:
            pygame.draw.circle(s, (200, 205, 215), p, 3)
            pygame.draw.circle(s, (70, 75, 85), p, 3, 1)
        return s

    def _make_mirror_tile(self):
        """白灰镜面墙瓦片：亮白主体 + 高光斜线 + 深灰描边（辨识度高）。"""
        s = pygame.Surface((CELL, CELL))
        s.fill(C_MIRROR_DK)
        pygame.draw.rect(s, C_MIRROR, (2, 2, CELL - 4, CELL - 4))
        # 镜面高光：右上→左下斜向反光带
        pygame.draw.line(s, C_MIRROR_HI, (CELL - 14, 4), (CELL - 4, 14), 4)
        pygame.draw.line(s, C_MIRROR_HI, (CELL - 26, 8), (CELL - 8, 26), 3)
        pygame.draw.line(s, C_MIRROR_HI, (4, CELL - 10), (14, CELL - 4), 3)
        # 内圈装饰线
        pygame.draw.rect(s, C_MIRROR_DK, (10, 10, CELL - 20, CELL - 20), 1)
        return s

    def solid(self, cx, cy):
        """是否实体（铁/砖/镜面墙/基地都可阻挡坦克）。"""
        if not (0 <= cx < GRID and 0 <= cy < GRID):
            return True
        return self.grid[cy][cx] in (1, 2, MIRROR_WALL, 4)

    def destroy(self, cx, cy):
        """摧毁砖墙（镜面墙不可摧毁）。"""
        if 0 <= cx < GRID and 0 <= cy < GRID and self.grid[cy][cx] == 2:
            self.grid[cy][cx] = 0

    def draw(self, surf, t, danger):
        """绘制地板+墙体（铁/砖/镜面）+基地老鹰（呼吸灯）+边缘镜面边框。"""
        surf.blit(self.floor, (0, 0))
        for cy in range(GRID):
            for cx in range(GRID):
                v = self.grid[cy][cx]
                if v == 1:
                    surf.blit(self.iron_tile, (cx * CELL, cy * CELL))
                elif v == 2:
                    surf.blit(self.brick_tile, (cx * CELL, cy * CELL))
                elif v == MIRROR_WALL:
                    surf.blit(self.mirror_tile, (cx * CELL, cy * CELL))
                elif v == 4 and cx == 11 and cy == 22:
                    # 基地占2×2单位，仅左上角格子负责绘制老鹰（48×48）
                    self._draw_base(surf, t, danger)
        # 地图边缘=镜面墙：绘制一圈白灰镜面边框（子弹撞边界=镜面反弹/消失）
        pygame.draw.rect(surf, C_MIRROR, (0, 0, LOGICAL_W, LOGICAL_H), 6)
        pygame.draw.rect(surf, C_MIRROR_HI, (0, 0, LOGICAL_W, LOGICAL_H), 2)

    def _draw_base(self, surf, t, danger):
        """老鹰标志（48×48）：亮度随 sin(t) 在 150~255 间呼吸；受威胁时红框警报。"""
        r = self.base_rect
        b = 150 + 105 * (0.5 + 0.5 * math.sin(t * 1.5))
        cx, cy = r.centerx, r.centery
        gold = (int(b), int(b * 0.92), int(b * 0.55))
        # 身体
        pygame.draw.ellipse(surf, gold, (cx - 14, cy - 4, 28, 14))
        # 双翼
        pygame.draw.polygon(surf, gold, [(cx - 12, cy - 2), (cx - 26, cy - 12), (cx - 20, cy + 2)])
        pygame.draw.polygon(surf, gold, [(cx + 12, cy - 2), (cx + 26, cy - 12), (cx + 20, cy + 2)])
        # 尾羽
        pygame.draw.polygon(surf, gold, [(cx - 6, cy + 5), (cx, cy + 14), (cx + 6, cy + 5)])
        # 头与喙
        pygame.draw.circle(surf, gold, (cx, cy - 6), 6)
        pygame.draw.polygon(surf, (int(b * 0.7), int(b * 0.6), int(b * 0.4)),
                            [(cx, cy - 8), (cx + 8, cy - 5), (cx, cy - 4)])
        if danger:
            pygame.draw.rect(surf, (255, 60, 60), r, 2)


# ==================== 子弹 ====================
class Bullet:
    """6×6(玩家) / 8×8(敌方) 碰撞箱；玩家带白色拖尾，敌方橙色方块+红描边。
    新机制：所有子弹最多存在 BULLET_LIFE(5秒)；玩家子弹命中白灰镜面墙可镜面反弹。"""
    def __init__(self, x, y, ang, friendly, size, speed, life=None):
        self.x, self.y = x, y
        self.vx, self.vy = math.cos(ang) * speed, math.sin(ang) * speed
        self.friendly = friendly
        self.size = size
        self.dead = False
        self.trail = []
        self.life = life if life is not None else BULLET_LIFE  # 存在时间（升级可+4s）

    def rect(self):
        return pygame.Rect(int(self.x - self.size / 2), int(self.y - self.size / 2), self.size, self.size)

    def update(self, game):
        self.trail.append((self.x, self.y))
        if len(self.trail) > 5:
            self.trail.pop(0)
        self.life -= DT
        if self.life <= 0:               # 5秒寿命耗尽
            self.dead = True
            return
        self.x += self.vx
        self.y += self.vy
        # 地图边缘=镜面墙：玩家子弹反弹，敌方子弹消失（BORDER_BOUNCE）
        if BORDER_BOUNCE:
            hit_border = False
            if self.x < 8 or self.x > LOGICAL_W - 8:
                self.x = max(8, min(LOGICAL_W - 8, self.x))
                self.vx = -self.vx
                hit_border = True
            if self.y < 8 or self.y > LOGICAL_H - 8:
                self.y = max(8, min(LOGICAL_H - 8, self.y))
                self.vy = -self.vy
                hit_border = True
            if hit_border:
                if self.friendly:
                    game.particles += burst_particles(self.x, self.y, [(235, 238, 245)], 4, 1.4, 0.2, size=1.4)
                    play("bounce", 1, False)
                else:
                    self.dead = True
                return
        else:
            if not (-10 <= self.x <= LOGICAL_W + 10 and -10 <= self.y <= LOGICAL_H + 10):
                self.dead = True
                return
        cx, cy = int(self.x // CELL), int(self.y // CELL)
        if not (0 <= cx < GRID and 0 <= cy < GRID):
            return
        v = game.map.grid[cy][cx]
        if v == 2:                       # 砖墙：摧毁
            game.map.destroy(cx, cy)
            game.particles += brick_particles(cx * CELL + CELL / 2, cy * CELL + CELL / 2)
            self.dead = True
            return
        if v == MIRROR_WALL:             # 白灰镜面墙：玩家子弹反弹，敌方子弹消失
            if self.friendly:
                self.bounce(cx, cy, game)
            else:
                game.spark(self.x, self.y)
                self.dead = True
            return
        if v == 1:                       # 铁墙：火花
            game.spark(self.x, self.y)
            self.dead = True
            return
        if v == 4:                       # 基地：敌方子弹扣1血，玩家子弹无害消失
            if not self.friendly:
                game.base_damage("bullet")
            self.dead = True
            return
        # 坦克碰撞
        r = self.rect()
        if self.friendly:
            for e in game.enemies:
                if e.alive and r.colliderect(e.rect()):
                    game.hit_tank(self, e)
                    self.dead = True
                    return
        else:
            p = game.player
            if p.alive and p.inv <= 0 and r.colliderect(p.rect()):
                game.hit_tank(self, p)
                self.dead = True
                return

    def bounce(self, cx, cy, game):
        """镜面反弹：沿轨迹回退到镜面墙之外的最近位置（防炮口贴墙出生即入墙卡死），
        再按碰撞面翻转速度分量；子弹可继续飞行（寿命最多5秒），反复弹射形成反射弹道。"""
        # 沿轨迹向前回退，找到第一个不在镜面墙格内的位置
        for px, py in reversed(self.trail):
            gx, gy = int(px // CELL), int(py // CELL)
            if 0 <= gx < GRID and 0 <= gy < GRID and game.map.grid[gy][gx] != MIRROR_WALL:
                self.x, self.y = px, py
                break
        else:
            # 全程都在墙内（出生即入墙）：沿入射方向倒退2格强行出墙
            self.x -= self.vx * 2
            self.y -= self.vy * 2
        gx, gy = cx * CELL + CELL / 2, cy * CELL + CELL / 2
        # 子弹中心相对格子中心的偏移决定碰撞面：横偏大→撞竖面(翻转vx)，纵偏大→撞横面(翻转vy)
        if abs(self.x - gx) >= abs(self.y - gy):
            self.vx = -self.vx
        else:
            self.vy = -self.vy
        # 反弹火花 + 清脆"叮"声
        game.particles += burst_particles(self.x, self.y, [(235, 238, 245), (200, 210, 225)],
                                          6, 1.5, 0.25, size=1.5)
        play("bounce", 1, False)

    def draw(self, surf):
        if self.friendly:
            for i, (tx, ty) in enumerate(self.trail):       # 白色拖尾
                a = int(140 * (i + 1) / len(self.trail)) if self.trail else 0
                pygame.draw.circle(surf, (255, 255, 255), (int(tx), int(ty)), max(1, self.size // 3))
            pygame.draw.rect(surf, C_P_BULLET, self.rect()) # 亮黄实心
        else:
            pygame.draw.rect(surf, (255, 40, 40), self.rect().inflate(2, 2))  # 红色高亮
            pygame.draw.rect(surf, C_E_BULLET, self.rect())                   # 橙色主体


# ==================== 坦克基类 ====================
class Tank:
    """坦克基类：统一碰撞箱 TANK_HITBOX(20×20)，视觉 size×size（四周留2px空隙）。
    物理规则：单轴回退移动、互撞回退+硬直、炮口偏移生成子弹——全部在 Game 中统一执行。"""
    def __init__(self, x, y, ang, size, speed, hp, kind):
        # --- 空间状态 ---
        self.x, self.y = x, y          # 中心坐标（逻辑画布 624×624 内）
        self.angle = ang               # 朝向（弧度，0=右，逆时针）
        self.size = size               # 视觉尺寸（scout18/standard24/heavy30/player24）
        self.hit = TANK_HITBOX         # 统一碰撞箱边长 20
        self.px, self.py = x, y        # 帧前坐标快照（互撞回退基准，由 Game 每帧刷新）
        # --- 战斗状态 ---
        self.speed = speed             # 移动速度 px/帧
        self.hp = hp                   # 当前生命（重型=3，其余=1）
        self.kind = kind               # 型号标识（player/scout/standard/heavy）
        self.id = _TANK_SEQ[0]         # 全局唯一序号（同速互撞时编号大者让行/转向）
        _TANK_SEQ[0] += 1
        self.alive = True
        self.fire_timer = 0.0          # 开火冷却计时
        self.stun = 0.0                # 互撞 100ms 硬直（期间不能移动但可射击）
        self.flash_t = 0.0             # 受击闪白 0.1s 计时
        self.inertia = 0.0             # 惯性系数（启动加速/停止滑行，0~1）

    def rect(self):
        """碰撞矩形（以中心定位的 hit×hit 方块），所有碰撞判定使用它。"""
        h = self.hit // 2
        return pygame.Rect(int(self.x - h), int(self.y - h), self.hit, self.hit)

    def draw_body(self, surf, color):
        """车身绘制：1px黑色轮廓描边（第七章：任何背景清晰可辨）+ 履带纹 + 炮管。"""
        r = pygame.Rect(int(self.x - self.size / 2), int(self.y - self.size / 2), self.size, self.size)
        body = color if self.flash_t <= 0 else (255, 255, 255)   # 受击闪白（0.1s）
        pygame.draw.rect(surf, C_OUTLINE, r, 1)                  # 1px 黑描边
        pygame.draw.rect(surf, body, r.inflate(-2, -2))          # 车体主体
        # 履带纹（左右深色条，增强厚重感）
        dk = tuple(int(c * 0.55) for c in body)
        pygame.draw.rect(surf, dk, (r.x + 2, r.y + 2, 4, r.h - 4))
        pygame.draw.rect(surf, dk, (r.right - 6, r.y + 2, 4, r.h - 4))
        # 炮管：从车体中心沿朝向伸出
        ex, ey = math.cos(self.angle) * (self.size / 2), math.sin(self.angle) * (self.size / 2)
        pygame.draw.line(surf, C_OUTLINE, (self.x, self.y), (self.x + ex, self.y + ey), 4)
        pygame.draw.line(surf, body, (self.x, self.y), (self.x + ex, self.y + ey), 2)
        # 炮塔基座圆
        pygame.draw.circle(surf, C_OUTLINE, (int(self.x), int(self.y)), 5)
        pygame.draw.circle(surf, body, (int(self.x), int(self.y)), 4)

    def draw(self, surf):
        """默认绘制：调用 draw_body（敌方/玩家按需覆写额外特效）。"""
        self.draw_body(surf, self.color)


# ==================== 玩家坦克 ====================
class PlayerTank(Tank):
    """玩家坦克：WASD/方向键双模式实时输入、惯性手感、输入缓冲射击、重生无敌。"""
    def __init__(self, x, y, speed):
        super().__init__(x, y, -math.pi / 2, 24, speed, 1, "player")
        self.color = C_PLAYER
        self.fire_cd = PLAYER_FIRE_CD          # 0.4s 基础冷却
        self.bullet_size = BULLET_SIZE[0]      # 6×6
        self.inv = 0.0                         # 无敌时间（重生保护）
        self.armor = PLAYER_ARMOR              # 护甲：被击中3次才掉1命（上方三格小条）
        self.pending = False                   # 输入缓冲：冷却末段按下→冷却结束自动开火
        self.fire_held = False                 # 上一帧射击键状态（边沿检测）

    def update(self, game):
        """每帧更新：读键 → 转向 → 惯性 → 单轴移动 → 缓冲射击。"""
        # --- 计时 ---
        self.fire_timer -= DT
        self.stun -= DT
        if self.inv > 0:
            self.inv -= DT
        # --- 双模式输入：WASD / 方向键 ---
        # 双保险：事件驱动 key_state ∪ 实时 get_pressed（防中文输入法吞键/轮询异常）
        keys = pygame.key.get_pressed()
        ks = game.key_state
        def held(*codes):
            for c in codes:
                if ks.get(c, False):
                    return True
            return any(keys[c] for c in codes)
        dx = int(held(pygame.K_d, pygame.K_RIGHT)) - int(held(pygame.K_a, pygame.K_LEFT))
        dy = int(held(pygame.K_s, pygame.K_DOWN)) - int(held(pygame.K_w, pygame.K_UP))
        target = 0.0
        if dx or dy:
            # 朝向 = 移动方向（支持8向斜走）
            n = math.hypot(dx, dy)
            self.angle = math.atan2(dy / n, dx / n)
            target = 1.0
        # --- 手感惯性：启动加速0.05s / 停止滑行0.08s（极轻微，厚重感） ---
        k = INERTIA_ACCEL if target > self.inertia else INERTIA_DECEL
        self.inertia += (target - self.inertia) * (1 - math.exp(-DT / k))
        # --- 单轴回退移动（由 Game.move_tank 统一执行物理铁律） ---
        if self.stun <= 0 and self.inertia > 0.01:
            spd = self.speed * self.inertia
            game.move_tank(self, math.cos(self.angle) * spd, math.sin(self.angle) * spd)
        # --- 射击 + 输入缓冲：冷却最后0.1s内按下，自动在冷却结束瞬间开火 ---
        fire = held(pygame.K_j, pygame.K_SPACE)
        if fire and not self.fire_held and self.fire_timer <= FIRE_BUFFER:
            self.pending = True
        self.fire_held = fire
        if self.fire_timer <= 0:
            if self.pending or fire:
                game.fire_player(self)
                self.fire_timer = self.fire_cd
            self.pending = False

    def draw(self, surf):
        """无敌期按10Hz闪烁；无敌白环提示。"""
        if self.inv > 0 and int(time.time() * 10) % 2 == 0:
            return                              # 重生无敌闪烁
        self.draw_body(surf, self.color)
        # 护甲条：上方三格小条（被击中3次才掉1条命）
        for i in range(PLAYER_ARMOR):
            pygame.draw.rect(surf, (30, 34, 40),
                             (int(self.x - 11 + i * 8), int(self.y - self.size / 2 - 9), 6, 3))
            if i < self.armor:
                pygame.draw.rect(surf, (140, 255, 170),
                                 (int(self.x - 11 + i * 8), int(self.y - self.size / 2 - 9), 6, 3))
        if self.inv > 0:                        # 无敌白环
            pygame.draw.circle(surf, (255, 255, 255), (int(self.x), int(self.y)), self.size // 2 + 3, 1)


# ==================== 敌方坦克 ====================
class EnemyTank(Tank):
    """三阶AI：scout呆瓜 / standard猎手 / heavy预判炮（可偷家）。"""
    def __init__(self, x, y, spec, game):
        size = spec["size"]
        super().__init__(x, y, math.pi / 2, size, game.player_speed * ENEMY_SPEED_FACTOR * spec["speed_m"],
                         spec["hp"], spec["ai"])
        self.color = C_ENEMY
        # 攻击速度 = 基准 × 波次系数（第1波40%较慢，每波+10%，上限120%）
        self.fire_cd = spec["cd"] / game.enemy_fire_speed_factor()
        self.decide_t = random.uniform(0.1, AI_DECISION)
        self.slide_t = 0.0
        self.stuck = 0
        self.rushing = False                    # 偷家模式
        self.hold_t = 0.0
        # 呆滞脱困：1.2秒无有效位移则强制重新决策
        self.last_x, self.last_y = x, y
        self.stuck_t = 0.0

    def ai_decide(self, game):
        """行为规律（0.5s/次）：
        呆瓜  40%向基地渗透 + 60%随机漫游（漫游也有推进感）；
        猎手  70%追玩家 + 30%奔基地；
        重型  警戒区外瞄准玩家，进入警戒区强制偷家。
        所有方向都经过【可行性探测】，不会选入死路。"""
        px, py = game.player.x, game.player.y
        base = (LOGICAL_W / 2, LOGICAL_H)
        if self.kind == "scout":
            if random.random() < 0.4:                       # 40% 向基地渗透（有明确目标）
                want = snap8(angle_to(self.x, self.y, base[0], base[1]))
            else:                                           # 60% 随机漫游
                want = random.choice([i * math.pi / 4 for i in range(8)])
        elif self.kind == "standard":
            target = (px, py) if random.random() < 0.7 else base
            want = snap8(angle_to(self.x, self.y, target[0], target[1]))
        else:  # heavy
            if self.y > LOGICAL_H * BASE_ALERT_Y:
                self.rushing = True                         # 强制偷家（直线冲基地）
                self.angle = angle_to(self.x, self.y, LOGICAL_W / 2, LOGICAL_H - 12)
                return
            want = angle_to(self.x, self.y, px, py)
        self.angle = self._pick_direction(game, want)

    def _pick_direction(self, game, want):
        """方向探测：候选=[目标, ±45°, ±90°, 180°]，选第一个前方2格可通行者；
        全部被堵才掉头 —— 杜绝选入死胡同与原地打转。"""
        probe = CELL * 2
        for k in (0, 1, -1, 2, -2, 4):
            a = want + k * math.pi / 4
            if not game.tank_blocked(self, self.x + math.cos(a) * probe,
                                     self.y + math.sin(a) * probe):
                return a
        return want + math.pi

    def los(self, game, tx, ty):
        """视线检测：沿途无实体墙才可开火（防隔墙狙击）。"""
        d = math.hypot(tx - self.x, ty - self.y)
        steps = max(1, int(d / 12))
        for i in range(1, steps):
            x = self.x + (tx - self.x) * i / steps
            y = self.y + (ty - self.y) * i / steps
            if game.map.solid(int(x // CELL), int(y // CELL)):
                return False
        return True

    def ai_fire(self, game):
        if self.fire_timer > 0 or self.rushing:
            return
        px, py = game.player.x, game.player.y
        d = math.hypot(px - self.x, py - self.y)
        aim = None
        if self.kind == "scout" and d < 420:
            aim = self.angle                      # 呆瓜：朝当前方向乱射
        elif self.kind == "standard":
            if self.los(game, px, py) and (abs(self.angle - angle_to(self.x, self.y, px, py)) < 0.9 or d < 260):
                aim = angle_to(self.x, self.y, px, py)
        elif self.kind == "heavy":
            if self.los(game, px, py):
                aim = angle_to(self.x, self.y, px, py) + random.uniform(-math.radians(5), math.radians(5))
        if aim is not None:
            game.fire_enemy(self, aim)
            self.fire_timer = self.fire_cd * random.uniform(0.85, 1.15)

    def update(self, game):
        """敌方每帧更新：呆滞检测 → 决策刷新(0.5s) → 让行 → 移动(防卡死) → 开火。
        冰冻全场生效期间：不能移动也不能攻击（完全定身）。"""
        if game.freeze_t > 0:
            return                               # 被冰冻：动弹不得
        # --- 各类计时 ---
        self.fire_timer -= DT
        self.stun -= DT
        self.slide_t -= DT
        self.decide_t -= DT
        self.hold_t -= DT
        # --- 呆滞脱困：1.2秒内位移<1px → 强制重新决策（防卡死） ---
        if math.hypot(self.x - self.last_x, self.y - self.last_y) < 1.0:
            self.stuck_t += DT
        else:
            self.stuck_t = 0
        self.last_x, self.last_y = self.x, self.y
        if self.stuck_t > 1.2:
            self.stuck_t = 0
            self.decide_t = 0
            self.slide_t = 0
            if self.rushing:
                self.angle = angle_to(self.x, self.y, LOGICAL_W / 2, LOGICAL_H - 12)
            else:
                self.ai_decide(game)
        # --- 决策刷新 0.5s/次（非每帧，节省CPU） ---
        if self.decide_t <= 0:
            self.decide_t = game.ai_decision
            if self.slide_t <= 0:                # 滑行锁定期间不重新决策（防抽搐）
                self.ai_decide(game)
        # --- 间距保持：间距<20px 时慢速者让行；同速时编号大者让行（避免双让死锁） ---
        for e in game.enemies:
            if e is not self and e.alive:
                if math.hypot(e.x - self.x, e.y - self.y) < HOLD_GAP:
                    slower = self.speed < e.speed or (self.speed == e.speed and self.id > e.id)
                    if slower:
                        self.hold_t = max(self.hold_t, 0.15)
                        break
        if self.stun > 0 or self.hold_t > 0:
            return                               # 硬直/让行中：本帧不动（可射击）
        # --- 移动（偷家模式移速+20%） ---
        spd = self.speed * (RUSH_SPEED_M if self.rushing else 1.0)
        moved = game.move_tank(self, math.cos(self.angle) * spd, math.sin(self.angle) * spd)
        if not moved and self.slide_t <= 0:
            # 壁障滑行：按 [±45°, ±90°] 顺序探测绕行方向，锁定0.25s防抽搐
            for k in (1, -1, 2, -2):
                a = self.angle + k * math.pi / 4
                if not game.tank_blocked(self, self.x + math.cos(a) * (CELL + 4),
                                         self.y + math.sin(a) * (CELL + 4)):
                    self.angle = a
                    break
            else:
                self.angle += math.pi            # 四面全堵：掉头
            self.slide_t = SLIDE_LOCK
            self.stuck += 1
            if self.stuck >= 3:                  # 连续3次卡死：直接掉头180°
                self.angle += math.pi
                self.stuck = 0
        elif moved:
            self.stuck = 0
        self.ai_fire(game)                       # 冷却结束且满足条件才开火

    def draw(self, surf):
        if self.flash_t > 0:
            self.draw_body(surf, (255, 255, 255))       # 闪白
        else:
            self.draw_body(surf, self.color)
        if self.kind == "heavy" and self.hp < HEAVY_HP:  # 重型血条
            for i in range(HEAVY_HP):
                pygame.draw.rect(surf, (80, 80, 80),
                                 (int(self.x - 11 + i * 8), int(self.y - self.size / 2 - 8), 6, 3))
                if i < self.hp:
                    pygame.draw.rect(surf, (255, 240, 120),
                                     (int(self.x - 11 + i * 8), int(self.y - self.size / 2 - 8), 6, 3))

    def draw_ice(self, surf):
        """冰冻覆盖：半透明冰蓝方块 + 冰晶高光（其余场景保持原色）。"""
        r = pygame.Rect(int(self.x - self.size / 2), int(self.y - self.size / 2), self.size, self.size)
        ice = pygame.Surface((r.w, r.h), pygame.SRCALPHA)
        ice.fill((120, 190, 255, 120))
        surf.blit(ice, r.topleft)
        pygame.draw.rect(surf, (210, 240, 255), r, 1)
        pygame.draw.line(surf, (235, 250, 255), (r.x + 4, r.y + 4), (r.x + r.w - 6, r.y + r.h - 6), 2)
        pygame.draw.line(surf, (235, 250, 255), (r.x + r.w - 4, r.y + 4), (r.x + 6, r.y + r.h - 6), 2)


# ==================== 道具 ====================
class Item:
    """星星道具：击毁敌方20%概率掉落，缓缓下落并旋转，拾取后+1 EXP（Z序在敌方之下）。"""
    def __init__(self, x, y):
        self.x, self.y = x, y          # 中心坐标
        self.t = ITEM_LIFE             # 存活 8 秒后消失
        self.vy = 0.5                  # 缓慢下落速度

    def update(self):
        """每帧下落；返回 False 表示应被回收。"""
        self.t -= DT
        self.y += self.vy * DT
        return self.t > 0

    def draw(self, surf):
        """旋转五角星：内圈4px外圈9px交替，2rad/s 自转；消失前淡出。"""
        a = 255 if self.t > 1.5 else int(255 * (self.t / 1.5))
        pts = []
        for i in range(10):
            r = 9 if i % 2 == 0 else 4
            ang = time.time() * 2 + i * math.pi / 5
            pts.append((self.x + math.cos(ang) * r, self.y + math.sin(ang) * r))
        pygame.draw.polygon(surf, (255, 215, 0), pts)    # 旋转星星


# ==================== HUD / UI ====================
class UI:
    """界面层：HUD三栏（半透明黑底）+ 主菜单 + 结算 + 叠加层。
    绘制在逻辑画布上、先于缩放，因此【不参与屏幕震动】（第七章）。"""
    def __init__(self, game):
        self.g = game
        # HUD 底板：46px 半透明黑条（alpha 175）
        self.hud_bg = pygame.Surface((LOGICAL_W, 46))
        self.hud_bg.set_alpha(175)
        self.hud_bg.fill(C_HUD_BG)
        # 天色调色板
        self.dusk = pygame.Surface((LOGICAL_W, LOGICAL_H), pygame.SRCALPHA)
        self.dusk.fill((255, 160, 40, 36))
        self.night = pygame.Surface((LOGICAL_W, LOGICAL_H), pygame.SRCALPHA)
        self.night.fill((10, 20, 80, 92))
        self.gold = pygame.Surface((LOGICAL_W, LOGICAL_H), pygame.SRCALPHA)
        self.dim = pygame.Surface((LOGICAL_W, LOGICAL_H), pygame.SRCALPHA)
        self.dim.fill((0, 0, 0, 170))
        self.menu_bg = self._make_menu_bg()        # 蓝紫渐变简约背景（预渲染）
        self.fog_surf = pygame.Surface((LOGICAL_W, LOGICAL_H), pygame.SRCALPHA)
        self.fog_surf.fill((100, 170, 255, 90))     # 冰冻蓝雾（席卷特效用）

    # ---- 小图形 ----
    def _heart(self, surf, x, y, s, color):
        pygame.draw.circle(surf, color, (int(x - s / 3), int(y - s / 3)), int(s / 2.5))
        pygame.draw.circle(surf, color, (int(x + s / 3), int(y - s / 3)), int(s / 2.5))
        pygame.draw.polygon(surf, color, [(int(x - s / 1.7), int(y - s / 9)),
                                          (int(x + s / 1.7), int(y - s / 9)), (int(x), int(y + s / 1.7))])

    def _house(self, surf, x, y, s, color):
        pygame.draw.rect(surf, color, (int(x - s / 2), int(y - s / 6), int(s), int(s / 1.5)))
        pygame.draw.polygon(surf, color, [(int(x - s / 1.6), int(y - s / 6)),
                                          (int(x + s / 1.6), int(y - s / 6)), (int(x), int(y - s / 1.2))])

    def _bolt(self, surf, x, y, s, color):
        pygame.draw.polygon(surf, color, [(int(x + s / 3), int(y - s / 2)), (int(x - s / 3), int(y)),
                                          (int(x), int(y)), (int(x - s / 3), int(y + s / 2)),
                                          (int(x + s / 3), int(y - s / 8)), (int(x), int(y - s / 8))])

    def _snowball(self, surf, x, y, r, active):
        """雪花状圆球：冰蓝圆底 + 六臂雪花（技能球图标）。"""
        col = (90, 190, 255) if active else (70, 80, 96)
        pygame.draw.circle(surf, (30, 60, 90) if active else (40, 44, 54), (int(x), int(y)), r + 2)
        pygame.draw.circle(surf, col, (int(x), int(y)), r)
        pygame.draw.circle(surf, (200, 235, 255), (int(x), int(y)), r, 1)
        for k in range(6):                       # 六臂雪花
            a = k * math.pi / 3
            ex, ey = x + math.cos(a) * (r - 3), y + math.sin(a) * (r - 3)
            pygame.draw.line(surf, (235, 250, 255), (x, y), (ex, ey), 2)
            bx, by = x + math.cos(a) * (r - 7), y + math.sin(a) * (r - 7)
            pygame.draw.line(surf, (235, 250, 255),
                             (bx - math.sin(a) * 3, by + math.cos(a) * 3),
                             (bx + math.sin(a) * 3, by - math.cos(a) * 3), 2)

    # ---- 主菜单背景：蓝紫渐变 + 柔和光晕（简约） ----
    def _make_menu_bg(self):
        s = pygame.Surface((LOGICAL_W, LOGICAL_H))
        top = (26, 18, 66)                       # 顶部深蓝紫
        bot = (92, 52, 136)                      # 底部亮紫
        for y in range(LOGICAL_H):
            t = y / max(1, LOGICAL_H - 1)
            c = (int(top[0] + (bot[0] - top[0]) * t),
                 int(top[1] + (bot[1] - top[1]) * t),
                 int(top[2] + (bot[2] - top[2]) * t))
            pygame.draw.line(s, c, (0, y), (LOGICAL_W, y))
        # 三团柔和光晕（增加层次但不喧宾夺主）
        glow = pygame.Surface((LOGICAL_W, LOGICAL_H), pygame.SRCALPHA)
        for gx, gy, gr, ga in [(0.50, 0.30, 340, 20), (0.20, 0.78, 300, 14), (0.80, 0.72, 280, 12)]:
            pygame.draw.circle(glow, (130, 90, 230, ga), (int(LOGICAL_W * gx), int(LOGICAL_H * gy)), gr)
        s.blit(glow, (0, 0))
        return s

    # ---- HUD 三栏（半透明黑底） ----
    def draw_hud(self, surf):
        """固定三栏布局：左=波次+经验条，中=剩余敌方+重型数量，右=命数+基地状态。"""
        surf.blit(self.hud_bg, (0, 0))
        g = self.g
        # 左栏：波次（经典 3/15，无限 12 ∞）+ 经验条
        wave_txt = f"WAVE {g.wave}/{WAVE_TOTAL}" if g.mode == "classic" else f"WAVE {g.wave} ∞"
        draw_outlined_text(surf, wave_txt, 20, C_WHITE, pos=(10, 6), bold=True)
        prog = g.kill_count % KILLS_PER_UPGRADE
        draw_outlined_text(surf, f"击杀 {g.kill_count}", 14, C_GOLD, pos=(12, 30))
        bar = pygame.Rect(74, 32, 100, 8)
        pygame.draw.rect(surf, (40, 40, 46), bar)
        pygame.draw.rect(surf, C_GOLD, (bar.x, bar.y, int(bar.width * prog / KILLS_PER_UPGRADE), bar.h))
        draw_outlined_text(surf, f"升级 {prog}/{KILLS_PER_UPGRADE}", 11, (200, 208, 216), pos=(74, 40))
        # 中栏：剩余敌方 + 重型数量
        left = len(g.enemies) + len(g.roster)
        mx = LOGICAL_W * 0.34                      # 中栏随画布宽度自适应
        draw_outlined_text(surf, f"ENEMY: {left}", 20, C_WHITE, pos=(int(mx), 6), bold=True)
        heavy = sum(1 for e in g.enemies if e.kind == "heavy" and e.alive) +                 sum(1 for k in g.roster if k == "heavy")
        self._bolt(surf, int(mx) + 15, 38, 14, C_GOLD)
        draw_outlined_text(surf, f"× {heavy}", 15, C_WHITE, pos=(int(mx) + 27, 30))
        # 右栏：❤命数（5格血条，画心形图标）+ 基地状态（房子图标：安全绿/受损橙）
        rx = LOGICAL_W - 130                       # 右栏贴右
        for i in range(min(5, g.lives)):
            self._heart(surf, rx + i * 18, 20, 13, (255, 70, 90))
        if g.lives > 3:
            draw_outlined_text(surf, f"×{g.lives}", 15, C_WHITE, pos=(rx + 62, 12))
        self._house(surf, rx - 15, 40, 16, (80, 220, 120) if not g.danger else (255, 170, 60))
        st = "安全" if not g.danger else "受损"
        draw_outlined_text(surf, "基地" + st, 15, (80, 220, 120) if not g.danger else (255, 170, 60), pos=(rx, 30))
        # 冰冻全场技能球：固定在屏幕右侧，右下角显示次数
        sx, sy = LOGICAL_W - 26, LOGICAL_H - 150
        self._snowball(surf, sx, sy, 15, g.freeze_balls > 0 or g.freeze_t > 0)
        draw_outlined_text(surf, "I", 12, (210, 225, 240), center=(sx, sy + 26))
        draw_outlined_text(surf, f"×{g.freeze_balls}", 15, (120, 200, 255),
                           center=(sx + 22, sy + 4), bold=True)
        # 创作者角标
        draw_outlined_text(surf, "创作者：雾蓝白", 11, (190, 200, 210), pos=(LOGICAL_W - 96, 2))

    # ---- 叠加层 ----
    def draw_overlays(self, surf, t):
        """非HUD的动态层：战术提示/倒计时/章节标题/格言/升级金光/暂停/死亡/结算。"""
        g = self.g
        if g.state == "PLAYING":
            # 首波战术提示（仅一次，3秒）
            if g.wave_phase in ("countdown", "intro") and g.wave == 1 and g.tip_t > 0:
                draw_outlined_text(surf, "WASD移动 | J射击 | 优先保护基地 | 击毁坦克升级",
                                   16, (255, 230, 120), center=(LOGICAL_W / 2, LOGICAL_H - 26))
            if g.wave_phase == "countdown":
                # 波间倒计时：中央大数字 3…2…1…
                n = max(1, int(math.ceil(g.countdown)))
                draw_outlined_text(surf, str(n), 72, C_WHITE, center=(LOGICAL_W / 2, LOGICAL_H / 2 - 20), bold=True)
                draw_outlined_text(surf, "按Enter跳过等待", 16, (200, 210, 220), center=(LOGICAL_W / 2, LOGICAL_H / 2 + 44))
            if g.wave_phase in ("intro", "chapter"):
                # 章节过渡：大标题+子标题停留2秒
                title, sub = CHAPTERS[g.chapter_idx]
                draw_outlined_text(surf, title, 44, C_GOLD, center=(LOGICAL_W / 2, LOGICAL_H / 2 - 30), bold=True, kind="cartoon")
                draw_outlined_text(surf, sub, 22, C_WHITE, center=(LOGICAL_W / 2, LOGICAL_H / 2 + 26))
            if g.quote_t > 0 and g.wave_phase == "fighting":
                draw_outlined_text(surf, "「" + g.quote + "」", 17, (210, 220, 230),
                                   center=(LOGICAL_W / 2, LOGICAL_H - 30), alpha=min(255, int(255 * g.quote_t)))
            if g.gold_t > 0:                    # 升级金色闪屏（10帧）
                self.gold.fill((255, 215, 0, int(80 * g.gold_t / GOLD_FLASH_FRAMES)))
                surf.blit(self.gold, (0, 0))
        elif g.state == "UPGRADE":
            self.draw_upgrade(surf)
        elif g.state == "PAUSED":
            surf.blit(self.dim, (0, 0))
            if g.focus_lost:
                # 失焦自动暂停：点击窗口即自动恢复
                draw_outlined_text(surf, "已暂停（窗口失去焦点）", 44, C_WHITE,
                                   center=(LOGICAL_W / 2, LOGICAL_H / 2 - 40), bold=True)
                draw_outlined_text(surf, "点击游戏窗口即可继续", 22, (255, 200, 110),
                                   center=(LOGICAL_W / 2, LOGICAL_H / 2 + 16))
            else:
                draw_outlined_text(surf, "已暂停", 56, C_WHITE, center=(LOGICAL_W / 2, LOGICAL_H / 2 - 30), bold=True)
                draw_outlined_text(surf, "按Esc继续", 20, (210, 220, 230), center=(LOGICAL_W / 2, LOGICAL_H / 2 + 30))
            draw_outlined_text(surf, "若按键无反应：按 Shift 切换英文输入法", 15, (255, 190, 110),
                               center=(LOGICAL_W / 2, LOGICAL_H / 2 + 70))
        elif g.state == "DYING":
            draw_outlined_text(surf, "坦克被击毁！", 30, (255, 120, 120), center=(LOGICAL_W / 2, LOGICAL_H / 2 - 60))
            if g.lives > 0:
                draw_outlined_text(surf, f"剩余生命 ❤ ×{g.lives}", 20, C_WHITE,
                                   center=(LOGICAL_W / 2, LOGICAL_H / 2 - 24))
        elif g.state in ("GAMEOVER", "VICTORY"):
            self.draw_result(surf)

    # ---- 升级选择界面：三张卡片 + 确认按钮（游戏暂停） ----
    def upgrade_card_rects(self):
        """三张卡片的位置（与绘制/鼠标点击共用）。"""
        w, h, gap = 150, 200, 16
        cx0 = LOGICAL_W // 2 - (3 * w + 2 * gap) // 2
        y = 168
        return [pygame.Rect(cx0 + i * (w + gap), y, w, h) for i in range(3)]

    def upgrade_confirm_rect(self):
        """确认按钮位置。"""
        return pygame.Rect(LOGICAL_W // 2 - 90, 404, 180, 48)

    def draw_upgrade(self, surf):
        """升级界面：暗罩 + 三卡片（基地+4命 / 玩家+3命 / 子弹+4s）+ 确认按钮。"""
        g = self.g
        surf.blit(self.dim, (0, 0))
        draw_outlined_text(surf, "升 级 ！", 46, C_GOLD, center=(LOGICAL_W / 2, 86), bold=True, kind="cartoon")
        draw_outlined_text(surf, "每击败6辆坦克，选择一项强化", 17, (220, 228, 238),
                           center=(LOGICAL_W / 2, 130))
        cards = [("基地加固", "基地生命 +6", 0, (90, 225, 130)),
                 ("生命补充", "玩家生命 +3", 1, (255, 90, 110)),
                 ("冰冻全场", "技能球+1（I键释放）", 2, (120, 200, 255))]
        for i, (title, desc, idx, col) in enumerate(cards):
            rc = self.upgrade_card_rects()[i]
            # 卡片底板：选中金框高亮
            pygame.draw.rect(surf, (30, 34, 48), rc)
            if g.upgrade_choice == i:
                pygame.draw.rect(surf, C_GOLD, rc, 3)
                pygame.draw.rect(surf, (50, 54, 74), rc.inflate(-8, -8))
            else:
                pygame.draw.rect(surf, (90, 96, 118), rc, 1)
            # 卡片图标
            icx, icy = rc.centerx, rc.y + 52
            if i == 0:
                self._house(surf, icx, icy, 30, col)
            elif i == 1:
                self._heart(surf, icx, icy, 30, col)
            else:
                self._snowball(surf, icx, icy, 16, True)   # 冰冻全场：雪花圆球
            # 编号 + 标题 + 描述
            draw_outlined_text(surf, str(i + 1), 20, C_GOLD, center=(rc.centerx, rc.y + 96), bold=True)
            draw_outlined_text(surf, title, 20, C_WHITE, center=(rc.centerx, rc.y + 126), bold=True)
            draw_outlined_text(surf, desc, 16, col, center=(rc.centerx, rc.y + 158))
        # 确认按钮
        cr = self.upgrade_confirm_rect()
        pygame.draw.rect(surf, (40, 92, 60), cr)
        pygame.draw.rect(surf, C_GOLD, cr, 2)
        draw_outlined_text(surf, "确认选择", 22, C_WHITE, center=cr.center, bold=True)
        draw_outlined_text(surf, "1/2/3 或 ←/→ 选择 · Enter/空格 确认 · 也可鼠标点击",
                           14, (190, 200, 212), center=(LOGICAL_W / 2, 480))

    def draw_result(self, surf):
        """结算页：经典胜利 / 失败原因 / 无限挑战纪录。"""
        g = self.g
        surf.blit(self.dim, (0, 0))
        if g.state == "GAMEOVER":
            # 残阳效果：地平线上一轮暗红落日 + 血色光晕（失败氛围）
            sun = pygame.Surface((LOGICAL_W, LOGICAL_H), pygame.SRCALPHA)
            for r, a in [(300, 14), (230, 18), (170, 22), (120, 26), (80, 30)]:
                pygame.draw.circle(sun, (200, 40, 30, a), (LOGICAL_W // 2, LOGICAL_H - 40), r)
            surf.blit(sun, (0, 0))
        if g.state == "VICTORY":
            draw_outlined_text(surf, "国土光复！", 64, C_GOLD, center=(LOGICAL_W / 2, LOGICAL_H / 2 - 90), bold=True, kind="cartoon")
            mm = int(g.elapsed) // 60
            ss = int(g.elapsed) % 60
            draw_outlined_text(surf, f"总用时 {mm:02d}:{ss:02d}", 28, C_WHITE, center=(LOGICAL_W / 2, LOGICAL_H / 2 - 8))
            draw_outlined_text(surf, "15波敌军全数歼灭，老鹰依然屹立！", 18, (210, 220, 230),
                               center=(LOGICAL_W / 2, LOGICAL_H / 2 + 30))
        else:
            reason = g.reason
            draw_outlined_text(surf, reason, 56, (255, 90, 90) if reason == "基地被毁" else (255, 200, 120),
                               center=(LOGICAL_W / 2, LOGICAL_H / 2 - 90), bold=True, kind="cartoon")
            if g.mode == "classic":
                draw_outlined_text(surf, "战败…", 30, C_WHITE, center=(LOGICAL_W / 2, LOGICAL_H / 2 - 20))
            else:
                draw_outlined_text(surf, f"你守住了 {g.survived} 波！", 32, C_WHITE, center=(LOGICAL_W / 2, LOGICAL_H / 2 - 20))
                if g.record_broken:
                    draw_outlined_text(surf, "★ 新纪录！ ★", 26, C_GOLD, center=(LOGICAL_W / 2, LOGICAL_H / 2 + 24))
                else:
                    draw_outlined_text(surf, f"最高纪录 {g.best} 波", 20, (210, 220, 230),
                                       center=(LOGICAL_W / 2, LOGICAL_H / 2 + 26))
        draw_outlined_text(surf, "Space 重开 | Esc 回主菜单", 18, C_WHITE, center=(LOGICAL_W / 2, LOGICAL_H / 2 + 90))
        draw_outlined_text(surf, "创作者：雾蓝白", 13, (190, 200, 210), center=(LOGICAL_W / 2, LOGICAL_H - 14))

    def menu_option_rects(self):
        """主菜单三个选项的点击区域（与绘制/鼠标悬停共用）。"""
        return [pygame.Rect(LOGICAL_W // 2 - 160, 330 + i * 62 - 20, 320, 40) for i in range(3)]

    def menu_back_rect(self):
        """说明页返回区域。"""
        return pygame.Rect(LOGICAL_W // 2 - 150, LOGICAL_H - 46, 300, 40)

    def draw_menu(self, surf, t):
        """主菜单：蓝紫渐变简约背景 + 经典战役/无限挑战/游戏说明 三选项。"""
        surf.blit(self.menu_bg, (0, 0))          # 蓝紫渐变背景（不再叠加黑罩，干净通透）
        # 顶部黄色提示：按键无效时按 Shift 切换英文输入法
        draw_outlined_text(surf, "按键无效？按 Shift 切换英文输入法（中/英切换）",
                           16, (255, 208, 60), center=(LOGICAL_W / 2, 44))
        draw_outlined_text(surf, GAME_TITLE, 80, C_GOLD, center=(LOGICAL_W / 2, 150), bold=True, kind="cartoon")
        draw_outlined_text(surf, "经典复刻 · 终极版 " + VERSION, 20, (225, 232, 240), center=(LOGICAL_W / 2, 224))
        opts = ["经典战役（10波）", "无限挑战（无尽）", "游戏说明"]
        for i, s in enumerate(opts):
            y = 330 + i * 62
            mark = "▶ " if i == self.g.menu_idx else "   "
            color = C_GOLD if i == self.g.menu_idx else (215, 222, 232)
            draw_outlined_text(surf, mark + s, 30, color, center=(LOGICAL_W / 2, y), bold=(i == self.g.menu_idx))
        if self.g.best > 0:
            draw_outlined_text(surf, f"无限挑战最高纪录：{self.g.best} 波", 18, (150, 225, 165),
                               center=(LOGICAL_W / 2, 532))
        draw_outlined_text(surf, "↑/↓ 或 W/S 选择 · Enter/点击 确认（支持鼠标）", 17, (200, 210, 222),
                           center=(LOGICAL_W / 2, 580))
        draw_outlined_text(surf, "游戏内：WASD/方向键移动 J/空格射击 Esc暂停", 15, (180, 192, 205),
                           center=(LOGICAL_W / 2, 612))
        draw_outlined_text(surf, "创作者：雾蓝白", 14, (205, 215, 228), center=(LOGICAL_W / 2, LOGICAL_H - 18))
        # 菜单装饰粒子
        for p in self.g.menu_dust:
            p.draw(surf)

    def draw_help(self, surf):
        """游戏说明页：游戏内容说明 + 操作说明。"""
        surf.blit(self.menu_bg, (0, 0))
        draw_outlined_text(surf, "游戏说明", 44, C_GOLD, center=(LOGICAL_W / 2, 60), bold=True, kind="cartoon")
        lines = [
            ("游戏内容", (255, 208, 60), True),
            ("· 经典战役：10波固定流程，全歼敌军且基地存活即胜利", (215, 222, 232), False),
            ("  —— 第一章1-4波 / 第二章5-7波 / 第三章8-10波", (215, 222, 232), False),
            ("· 无限挑战：无尽波次，最高波次自动记录", (215, 222, 232), False),
            ("· 基地有6点生命（老鹰下方血条），被击中6次才会失败", (215, 222, 232), False),
            ("· 玩家有5条命：每损失2条命才返回复活点（其余原地复活）", (215, 222, 232), False),
            ("· 玩家护甲：被敌方击中3次才掉1条命（坦克上方三格小条）", (215, 222, 232), False),
            ("· 每击败6辆坦克触发升级：基地+6命 / 玩家+3命 / 冰冻球+1", (215, 222, 232), False),
            ("· 敌方移动速度=玩家70%（全程保持不变）", (215, 222, 232), False),
            ("· 敌方攻击速度：第1波=原速度40%（较弱），每过一波+10%", (215, 222, 232), False),
            ("  —— 最高120%，敌人会逐渐变强！", (255, 196, 120), False),
            ("· 白灰镜面墙：不可摧毁，玩家子弹命中可反弹（敌方无效）", (215, 222, 232), False),
            ("· 敌方三阶AI：轻型侦察 / 猎手追踪 / 重型预判炮（会偷家）", (215, 222, 232), False),
            ("· 冰冻全场：一次性技能球，敌人5秒不能动也不能攻击", (215, 222, 232), False),
            ("  —— 升级卡片③领取，可叠加；屏幕右侧雪花球显示次数", (215, 222, 232), False),
            ("操作说明", (255, 208, 60), True),
            ("· 移动：WASD 或 方向键    射击：J 或 空格（含输入缓冲）", (215, 222, 232), False),
            ("· 暂停：Esc（0.3秒防抖）  跳倒计时：Enter", (215, 222, 232), False),
            ("· 冰冻全场：按 I 键释放（蓝雾席卷，敌人冻成冰块）", (215, 222, 232), False),
            ("· 升级选择：1/2/3 或 ←/→ + Enter/空格 确认", (215, 222, 232), False),
            ("· 调试：D(碰撞箱/FPS) N(结束本波) L(命数+1)", (215, 222, 232), False),
            ("· 若按键无反应：按 Shift 切换英文输入法", (255, 196, 120), False),
        ]
        y = 94
        for text, col, bold in lines:
            draw_outlined_text(surf, text, 15 if not bold else 18, col, center=(LOGICAL_W / 2, y), bold=bold)
            y += 22 if not bold else 28
        draw_outlined_text(surf, "按 Esc / Enter 或点击此处返回主菜单", 17, (200, 210, 222),
                           center=(LOGICAL_W / 2, LOGICAL_H - 26))
        # 菜单装饰粒子
        for p in self.g.menu_dust:
            p.draw(surf)
        # 菜单装饰粒子
        for p in self.g.menu_dust:
            p.draw(surf)


# ==================== 游戏主控 ====================
class Game:
    """状态机 + 波次管理 + 碰撞铁律 + 特效与音效调度。"""
    def __init__(self):
        try:
            pygame.mixer.pre_init(22050, -16, 1, 512)
        except Exception:
            pass
        pygame.init()
        init_sounds()
        self.clock = pygame.time.Clock()
        self.screen = pygame.display.set_mode((WINDOW_W, WINDOW_H), pygame.RESIZABLE)
        pygame.display.set_caption(f"{GAME_TITLE} {VERSION} · 创作者：{CREATOR}")
        self.surf = pygame.Surface((LOGICAL_W, LOGICAL_H))
        self.scale = 1.0
        self.off = (0, 0)
        self.recompute_scale()
        # 数值防呆钳位（第十二章）
        self.player_speed = clamp(clamp(P_SPEED, *P_SPEED_DESIGN), *P_SPEED_HARD)
        self.bullet_speed = clamp(clamp(BULLET_SPEED, *BULLET_DESIGN), *BULLET_HARD)
        if not BULLET_RATIO[0] <= self.bullet_speed / self.player_speed <= BULLET_RATIO[1]:
            self.bullet_speed = clamp(self.player_speed * 2.2, *BULLET_DESIGN)
            print(f"[clamp] 弹速/移速黄金公式越界，自动修正 BULLET_SPEED={self.bullet_speed}")
        self.ai_decision = clamp(AI_DECISION, *AI_COOLDOWN_HARD)
        self.ui = UI(self)
        self.best = self.load_best()
        self.running = True
        self.state = "MENU"
        self.menu_idx = 0                  # 主菜单选项（0经典/1无限/2游戏说明）
        self.menu_page = 0                 # 0=主菜单 1=游戏说明页
        self.debug_on = DEBUG
        self.last_esc = 0.0
        self.frame = 0
        # --- 输入健壮性（防输入法吞键/轮询失灵） ---
        self.key_state = {}                  # 事件驱动按键状态（与 get_pressed 取并集）
        self.focus_lost = False              # 失焦自动暂停标记
        self._activate_window()              # 强制窗口获得键盘焦点
        self.menu_dust = []
        self.map = Map()
        self.player = PlayerTank(0, 0, self.player_speed)
        self.enemies, self.bullets, self.items, self.particles, self.wrecks = [], [], [], [], []
        self.roster, self.wave, self.lives = [], 1, START_LIVES
        self.kill_count = 0                  # 本局累计击杀（每6杀升级）
        self.deaths_since = 0                # 距上次回复活点的死亡次数（每2命回一次）
        self.respawn_at_home = False         # 本次重生是否回复活点
        self.respawn_x = self.respawn_y = 0  # 原地复活位置
        self.upgrade_choice = 0              # 升级卡片选择（0/1/2）
        self.freeze_balls = 0                # 冰冻全场技能球数量（可叠加）
        self.freeze_t = 0.0                  # 当前冻结剩余时间
        self.freeze_fx_t = 0.0               # 蓝雾席卷特效计时
        self.base_hp = self.base_max_hp = BASE_HP    # 基地生命（血条6坦克单位）
        self.base_flash_t = 0.0              # 基地受击红闪
        self.base_hit_cd = 0.0               # 坦克接触伤害冷却
        self.wave_phase, self.countdown, self.tip_t = "intro", COUNTDOWN, TIP_TIME
        self.intro_t, self.chapter_t, self.chapter_idx = INTRO_TIME, 0, 0
        self.quote, self.quote_t = random.choice(QUOTES), QUOTE_TIME
        self.hitstop_t = self.shake_t = self.gold_t = 0.0
        self.danger = self.danger_cd = 0.0
        self.reason, self.survived, self.record_broken, self.elapsed = "", 0, False, 0.0
        self.start_time = time.time()
        self.fireworks_t = 0.0
        self.ambient_ch = -1
        self.playing_since = time.time()

    # ---------- 基础设施 ----------
    def recompute_scale(self):
        w, h = self.screen.get_size()
        self.scale = min(w / LOGICAL_W, h / LOGICAL_H)
        self.off = ((w - LOGICAL_W * self.scale) / 2, (h - LOGICAL_H * self.scale) / 2)

    def _activate_window(self):
        """强制游戏窗口获得键盘焦点（Windows），避免启动时焦点被控制台/其他窗口抢占。"""
        try:
            import ctypes
            hwnd = pygame.display.get_wm_info()["window"]
            ctypes.windll.user32.SetForegroundWindow(hwnd)
        except Exception:
            pass

    def logical_mouse(self):
        """屏幕鼠标坐标 → 逻辑画布坐标（窗口缩放适配）。"""
        mx, my = pygame.mouse.get_pos()
        return ((mx - self.off[0]) / self.scale, (my - self.off[1]) / self.scale)

    def best_path(self):
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), BEST_SCORE_FILE)

    def load_best(self):
        try:
            with open(self.best_path(), "r", encoding="utf-8") as f:
                return max(0, int(f.read().strip() or 0))
        except Exception:
            return 0

    def save_best(self, v):
        try:
            with open(self.best_path(), "w", encoding="utf-8") as f:
                f.write(str(v))
        except Exception:
            pass

    def tanks(self):
        return list(self.enemies) + [self.player]

    # ---------- 碰撞铁律 ----------
    def tank_blocked(self, tank, nx, ny):
        """碰撞查询：位置(nx,ny)的碰撞箱是否被墙体/基地格/其他坦克阻挡。
        铁墙(1)、砖墙(2)、基地格(4)均为实体；坦克之间互为障碍。"""
        hw = tank.hit // 2
        r = pygame.Rect(int(nx - hw), int(ny - hw), tank.hit, tank.hit)
        # 完全越出画布 → 视为阻挡（防边缘逃逸）
        if r.right <= 0 or r.left >= LOGICAL_W or r.bottom <= 0 or r.top >= LOGICAL_H:
            return True
        # 扫描碰撞箱覆盖的所有网格格（越界部分钳位到边界墙）
        x0, x1 = max(0, r.left // CELL), max(0, min(GRID - 1, (r.right - 1) // CELL))
        y0, y1 = max(0, r.top // CELL), max(0, min(GRID - 1, (r.bottom - 1) // CELL))
        for cy in range(y0, y1 + 1):
            row = self.map.grid[cy]
            for cx in range(x0, x1 + 1):
                if row[cx] in (1, 2, MIRROR_WALL, 4):
                    return True
        # 其他坦克阻挡（含玩家与所有敌方）
        for t in self.tanks():
            if t is tank or not t.alive:
                continue
            if r.colliderect(t.rect()):
                return True
        return False

    def move_tank(self, tank, dx, dy):
        """【单轴回退法】先尝试X轴，重叠则回退X；再尝试Y轴，重叠则回退Y。
        严禁对角线同时回退 —— 彻底杜绝蹭墙抖动。返回是否发生了位移。"""
        moved = False
        if dx != 0:
            nx = tank.x + dx
            if not self.tank_blocked(tank, nx, tank.y):
                tank.x = nx                    # X轴可行则更新
                moved = True
        if dy != 0:
            ny = tank.y + dy
            if not self.tank_blocked(tank, tank.x, ny):
                tank.y = ny                    # Y轴可行则更新
                moved = True
        return moved

    def resolve_tank_collisions(self):
        """坦克互撞铁律：移动后 Rect 重叠 → 双方回退至移动前坐标 + 各设100ms硬直（可射击）。
        敌我接触且玩家非无敌 → 玩家被撞毁；敌方触及基地扩展区 → 基地被毁。"""
        tanks = self.tanks()
        for i in range(len(tanks)):
            for j in range(i + 1, len(tanks)):
                a, b = tanks[i], tanks[j]
                if not (a.alive and b.alive) or not a.rect().colliderect(b.rect()):
                    continue
                is_p_a, is_p_b = a is self.player, b is self.player
                if is_p_a or is_p_b:
                    p = a if is_p_a else b
                    if p.inv <= 0:
                        self.player_hit(p)          # 敌我接触：玩家被撞毁
                        return
                a.x, a.y, b.x, b.y = a.px, a.py, b.px, b.py   # 双双回退至帧前坐标
                a.stun = b.stun = COLLIDE_STUN                # 100ms 硬直
                if not (is_p_a or is_p_b) and abs(a.speed - b.speed) < 0.01:
                    # 同速敌方互顶死锁：编号大者转向90°破局
                    hi = a if a.id > b.id else b
                    hi.angle += random.choice((-1, 1)) * math.pi / 2
        # 敌方触及基地（扩展44px判定区，弥补实体格阻挡间距）→ 基地扣1血
        for e in self.enemies:
            if e.alive and e.rect().colliderect(self.map.base_rect.inflate(44, 44)):
                self.base_damage("tank")
                return

    # ---------- 开火 ----------
    def fire_player(self, p):
        """玩家开火：【子弹从炮口中心生成，沿炮口方向偏移14px】杜绝出生即撞自身。"""
        mx = p.x + math.cos(p.angle) * MUZZLE_OFFSET     # 炮口中心 = 车体中心 + 朝向×14px
        my = p.y + math.sin(p.angle) * MUZZLE_OFFSET
        self.bullets.append(Bullet(mx, my, p.angle, True, p.bullet_size, self.bullet_speed))
        play("shot", 0, True)                             # 通道0：抢占式射击音
        self.particles += burst_particles(mx, my, [(255, 240, 160)], 3, 1.0, 0.15, size=1.6)  # 枪口火花

    def fire_enemy(self, e, ang):
        """敌方开火：同样从炮口偏移14px生成，8×8子弹（更大，压迫感）。"""
        mx = e.x + math.cos(ang) * MUZZLE_OFFSET
        my = e.y + math.sin(ang) * MUZZLE_OFFSET
        self.bullets.append(Bullet(mx, my, ang, False, BULLET_SIZE[1], self.bullet_speed))
        play("shot", 0, True)

    # ---------- 受击 / 死亡 ----------
    def spark(self, x, y):
        """铁墙被击中：金属火花。"""
        self.particles += burst_particles(x, y, [(255, 220, 120)], 4, 1.6, 0.25, size=1.8)

    def hit_tank(self, bullet, tank):
        """【打击感三连】1.Hit-Stop(0.06s冻结) 2.屏幕震动(3px,0.12s) 3.受击闪白(0.1s)。
        重型坦克：扣1HP + 后坐力4px（沿弹道反向，被挡忽略），HP归零才爆炸。"""
        self.hitstop_t = HITSTOP            # ① 命中瞬间逻辑冻结
        self.shake_t = max(self.shake_t, SHAKE_TIME)   # ② 屏幕震动
        tank.flash_t = FLASH_TIME           # ③ 受击闪白
        play("hit", 1, False)               # 通道1：允许叠加的命中音
        if tank is self.player:
            self.player_hit(tank)
            return
        tank.hp -= 1
        if tank.kind == "heavy":
            # 重型：后坐力4px（沿弹道反向，被挡则忽略）—— 感知"打中了但没穿"
            bl = math.hypot(bullet.vx, bullet.vy) or 1.0
            bx = -bullet.vx / bl * HEAVY_RECOIL
            by = -bullet.vy / bl * HEAVY_RECOIL
            if not self.tank_blocked(tank, tank.x + bx, tank.y) and not self.tank_blocked(tank, tank.x, tank.y + by):
                tank.x += bx
                tank.y += by
            if tank.hp <= 0:
                self.enemy_die(tank)
        elif tank.hp <= 0:
            self.enemy_die(tank)

    def enemy_die(self, tank):
        tank.alive = False
        play("explosion", 1, False)
        self.particles += explosion_particles(tank.x, tank.y)
        self.wrecks.append([tank.x, tank.y, tank.size, WRECK_TIME])   # 残骸X 5秒
        self.on_kill()                                                 # 击杀计数→升级
        if random.random() < ITEM_DROP_CHANCE:                        # 掉落星星道具
            self.items.append(Item(tank.x, tank.y))

    def player_hit(self, p):
        if p.inv > 0:
            return
        # 护甲机制：被敌方击中PLAYER_ARMOR(3)次才掉1条命（上方三格小条逐格消减）
        p.armor -= 1
        play("hit", 1, False)
        self.particles += burst_particles(p.x, p.y, [(255, 150, 150), (255, 255, 255)],
                                          6, 2.0, 0.3, size=2.0)
        if p.armor > 0:
            return                      # 护甲未耗尽：本次不掉命
        p.armor = PLAYER_ARMOR          # 护甲重置
        self.lives -= 1
        self.deaths_since += 1
        play("explosion", 1, False)
        self.particles += explosion_particles(p.x, p.y)
        p.alive = False
        if self.lives <= 0:
            self.game_over("生命归零")
        else:
            self.state = "DYING"
            self.dying_t = DYING_TIME
            # 重生策略：每损失2条命才返回复活点，其余死亡原地复活
            self.respawn_at_home = (self.deaths_since % 2 == 0)
            self.respawn_x, self.respawn_y = p.x, p.y

    def base_damage(self, source="bullet"):
        """基地受击：扣除1生命 + 红闪/震动/音效；生命耗尽才爆炸（显示玩家失败）。"""
        if self.state == "UPGRADE":
            return                                  # 升级暂停期间基地无敌
        if source == "tank" and self.base_hit_cd > 0:
            return                                  # 坦克接触伤害冷却（防贴脸秒杀）
        self.base_hit_cd = BASE_HIT_CD
        self.base_hp -= 1
        self.base_flash_t = 0.4                     # 血条红闪
        self.shake_t = max(self.shake_t, SHAKE_TIME)
        play("hit", 1, False)
        r = self.map.base_rect
        self.particles += burst_particles(r.centerx, r.centery, [(255, 90, 70)], 10, 2.2, 0.4, size=2.0)
        if self.base_hp <= 0:
            self.base_destroyed()

    def base_destroyed(self):
        """基地生命耗尽 → 爆炸 + 立即 Game Over，无视剩余命数。"""
        self.particles += explosion_particles(self.map.base_rect.centerx, self.map.base_rect.centery)
        self.particles += burst_particles(self.map.base_rect.centerx, self.map.base_rect.centery,
                                          [(255, 215, 0), (255, 255, 255)], 30, 3.6, 1.0, gravity=0.2, size=2.6)
        self.shake_t = max(self.shake_t, 0.3)
        play("explosion", 1, False)
        self.game_over("基地被毁")

    # ---------- 升级机制（新：每4杀一次，暂停三选一+确认） ----------
    def try_freeze(self):
        """释放冰冻全场技能：敌人5秒不能动也不能攻击，蓝雾席卷0.5秒。"""
        if self.freeze_balls > 0 and self.freeze_t <= 0 and self.state == "PLAYING":
            self.freeze_balls -= 1
            self.freeze_t = FREEZE_TIME
            self.freeze_fx_t = FREEZE_FX_TIME
            play("freeze", 1, False)
            self.shake_t = max(self.shake_t, 0.15)

    def chapter_for_wave(self, wave):
        """章节划分：第1-4波=第一章·钢铁黎明；5-7=第二章·暗影突袭；8-10=第三章·帝国反击。"""
        if wave <= 4:
            return 0
        if wave <= 7:
            return 1
        return 2

    def enemy_fire_speed_factor(self):
        """敌方攻击速度波次系数：第1波=原速度×40%（敌人变弱），
        每过一波+10%，最高120%——随波次逐渐恢复并反超。"""
        return min(ENEMY_CD_MAX, ENEMY_CD_BASE * (ENEMY_CD_GROWTH ** max(0, self.wave - 1)))

    def on_kill(self):
        """击杀计数：每击败 KILLS_PER_UPGRADE(4) 辆坦克触发一次升级选择（游戏暂停）。"""
        self.kill_count += 1
        if self.kill_count % KILLS_PER_UPGRADE == 0:
            self.upgrade_choice = 0                 # 默认选中卡片①
            self.state = "UPGRADE"                  # 进入升级界面（世界冻结）
            play("levelup", 1, False)               # 升级提示音阶

    def apply_upgrade(self, choice):
        """应用升级选择并恢复游戏：①基地生命+4 ②玩家生命+3 ③子弹存在时间+4秒。"""
        if choice == 0:
            self.base_max_hp += BASE_HP_STEP
            self.base_hp += BASE_HP_STEP            # 需多被击中4次才失败
        elif choice == 1:
            self.lives += 3                         # 右上角心数增加
        else:
            self.freeze_balls += 1                  # 冰冻全场技能球 +1（可叠加）
        play("levelup", 1, False)                   # 升级音阶（无黄光效果）
        self.state = "PLAYING"                      # 确认后恢复继续游戏

    # ---------- 波次 ----------
    def build_roster(self):
        """生成波次敌方名单（第五章配比）：
        第N波敌人数 = 5+N（经典）/ int(5+N×1.5)（无限）；
        1-5波 轻型70%/中型30%；6-10波 中型60%/重型40%；11-15波 中型40%/重型60%；
        重型第6波起出现、每波≤2辆。"""
        w = self.wave
        if self.mode == "classic":
            n = 5 + w                    # 经典：5+N
        else:
            n = int(5 + w * 1.5)         # 无限：5+N×1.5
        for (lo, hi), (r_s, r_m, r_h) in ENEMY_RATIOS:   # 按波次区间查配比
            if lo <= w <= hi:
                ratio = (r_s, r_m, r_h)
                break
        scout_n = round(n * ratio[0]) if w <= 5 else 0   # 轻型仅1-5波主力
        heavy_n = min(HEAVY_PER_WAVE, round(n * ratio[2])) if w >= HEAVY_AT_WAVE else 0
        std_n = max(0, n - scout_n - heavy_n)            # 剩余归中型（常驻）
        self.roster = ["scout"] * scout_n + ["standard"] * std_n + ["heavy"] * heavy_n
        random.shuffle(self.roster)      # 打乱出生顺序

    def start_countdown(self, advance=True):
        if advance:
            self.wave += 1
        self.build_roster()
        self.wave_phase = "countdown"
        self.countdown = COUNTDOWN
        self.quote = random.choice(QUOTES)
        self.quote_t = QUOTE_TIME
        self.last_tick = 4

    def wave_cleared(self):
        """当前波全部歼灭：胜利判定 / 章节过渡 / 下一波倒计时。"""
        if self.mode == "classic" and self.wave >= WAVE_TOTAL:
            self.victory()
            return
        if self.wave in (4, 7):                   # 第4、7波清空 → 章节过渡2秒
            self.wave_phase = "chapter"
            self.chapter_t = CHAPTER_TIME
            self.chapter_idx = self.chapter_for_wave(self.wave + 1)   # 进入下一章
        else:
            self.start_countdown()

    def victory(self):
        """经典15波全歼且基地存活 → 胜利：记录总用时、播放C-E-G-C上行琶音、启动烟花。"""
        self.state = "VICTORY"
        self.elapsed = time.time() - self.start_time   # 总用时
        play("victory", 1, False)                      # 上行琶音
        self.fireworks_t = 0.0                         # 烟花计时器

    def game_over(self, reason):
        """失败结算：记录原因；无限挑战写入最高波次至 best_score.txt 并提示新纪录；
        播放 C-Ab-F-C 小调下行琶音。"""
        self.state = "GAMEOVER"
        self.reason = reason             # "基地被毁" 或 "生命归零"
        self.survived = max(0, self.wave - 1)     # 已守住的波数
        self.record_broken = False
        if self.mode == "endless" and self.survived > self.best:
            self.best = self.survived    # 破纪录：写入本地文件
            self.save_best(self.best)
            self.record_broken = True
        play("defeat", 1, False)         # 失败琶音（通道1叠加）

    # ---------- 新游戏 / 重置 ----------
    def new_game(self, mode):
        """【完全重置】Space 重开：波次归零、命数恢复、经验/等级清零、地图重新随机、成长归零。
        开场流程：第一章标题(intro 2s) → 倒计时(3s) → 第1波开战。"""
        self.mode = mode                   # 经典战役 / 无限挑战
        self.map = Map()                   # 随机重绘三模板之一
        self.player = PlayerTank(*self._cell_center(*PLAYER_SPAWN), self.player_speed)
        self.enemies, self.bullets, self.items, self.particles, self.wrecks = [], [], [], [], []
        self.lives = START_LIVES           # 命数恢复
        self.kill_count = 0                # 击杀计数清零
        self.deaths_since = 0              # 死亡计数清零（重生策略重置）
        self.respawn_at_home = False
        self.upgrade_choice = 0
        self.freeze_balls = 0                # 冰冻技能球清零
        self.freeze_t = 0.0
        self.freeze_fx_t = 0.0
        self.base_hp = self.base_max_hp = BASE_HP    # 基地生命重置
        self.base_flash_t = 0.0
        self.base_hit_cd = 0.0
        self.wave = 1                      # 波次归零
        self.wave_phase = "intro"
        self.intro_t = INTRO_TIME
        self.chapter_idx = 0               # 第一章·钢铁黎明
        self.tip_t = TIP_TIME              # 首波战术提示
        self.start_time = time.time()      # 计时开始（胜利结算用）
        self.hitstop_t = self.shake_t = self.gold_t = 0.0
        self.danger = False
        self.danger_cd = 0.0
        self.countdown = COUNTDOWN
        self.last_tick = 4
        self.quote = random.choice(QUOTES) # 波次格言
        self.quote_t = QUOTE_TIME
        self.build_roster()
        self.state = "PLAYING"
        self.playing_since = time.time()
        if AUDIO_OK:
            self._set_ambient()            # 章节氛围音（第3章起）

    def _cell_center(self, cx, cy):
        """网格坐标 → 像素中心坐标。"""
        return (cx * CELL + CELL / 2, cy * CELL + CELL / 2)

    def _set_ambient(self):
        """第3章（夜间·帝国反击）起播放低鸣氛围循环（通道3）；其他章节静音。"""
        ch = 2 if self.chapter_idx >= 2 else -1
        if ch != self.ambient_ch:
            if ch < 0:
                play("ambient", 3, True, loops=0)
            else:
                play("ambient", 3, True, loops=-1)
            self.ambient_ch = ch

    # ---------- 主更新 ----------
    def update(self):
        """全局状态机：MENU → PLAYING ⇄ PAUSED → DYING → GAMEOVER/VICTORY。
        特效优先级：Hit-Stop > 震动 > 闪光 > 升级金光（同帧按序执行）。"""
        self.frame += 1
        t = time.time()
        # --- 主菜单：漂浮微尘背景 ---
        if self.state == "MENU":
            if random.random() < 0.15:
                self.menu_dust.append(Particle(random.uniform(0, LOGICAL_W), random.uniform(0, LOGICAL_H),
                                               random.uniform(-0.1, 0.1), random.uniform(-0.25, -0.05),
                                               random.uniform(2, 5), (180, 190, 200), 1.4, kind="spark", drag=1.0))
            self.menu_dust = [p for p in self.menu_dust if p.update(DT)]
            return
        # --- 暂停：世界完全静止 ---
        if self.state == "PAUSED":
            return
        # --- 升级选择：世界冻结，仅基地红闪计时走 ---
        if self.state == "UPGRADE":
            self.base_flash_t = max(0.0, self.base_flash_t - DT)
            self.base_hit_cd = max(0.0, self.base_hit_cd - DT)
            return
        # --- 结算：仅粒子存活；胜利时持续放烟花 ---
        if self.state in ("GAMEOVER", "VICTORY"):
            self.particles = [p for p in self.particles if p.update(DT)]
            if self.state == "VICTORY":                      # 胜利烟花（每0.4s一发）
                self.fireworks_t -= DT
                if self.fireworks_t <= 0:
                    self.fireworks_t = 0.4
                    self.particles += fireworks_particles(random.uniform(80, LOGICAL_W - 80),
                                                          random.uniform(60, 280))
            return
        # --- Hit-Stop：命中瞬间画面停滞0.06s（音效照常播放，震动/闪光计时照常走） ---
        if self.hitstop_t > 0:
            self.hitstop_t -= DT
            self.shake_t = max(0.0, self.shake_t - DT)
            for e in self.enemies:
                e.flash_t = max(0.0, e.flash_t - DT)
            self.player.flash_t = max(0.0, self.player.flash_t - DT)
            return
        # --- 全局特效/提示计时 ---
        self.shake_t = max(0.0, self.shake_t - DT)
        self.gold_t = max(0.0, self.gold_t - DT)             # 升级金色闪屏10帧
        self.quote_t = max(0.0, self.quote_t - DT)           # 波次格言
        self.tip_t = max(0.0, self.tip_t - DT)               # 首波战术提示
        self.base_flash_t = max(0.0, self.base_flash_t - DT)
        self.base_hit_cd = max(0.0, self.base_hit_cd - DT)
        self.freeze_t = max(0.0, self.freeze_t - DT)          # 冰冻剩余时间
        self.freeze_fx_t = max(0.0, self.freeze_fx_t - DT)    # 蓝雾特效计时

        # --- DYING：死亡动画（敌人继续行动，增加紧张感），随后重生 ---
        if self.state == "DYING":
            self.dying_t -= DT
            self.particles = [p for p in self.particles if p.update(DT)]
            self._update_enemies()
            self._update_bullets()
            if self.dying_t <= 0 and self.state == "DYING":
                # 重生：每损失2条命返回复活点（3秒无敌）；其余原地复活（1.5秒无敌）
                if self.respawn_at_home:
                    self.player.x, self.player.y = self._cell_center(*PLAYER_SPAWN)
                    self.player.inv = INVINCIBLE_TIME
                else:
                    self.player.x, self.player.y = self.respawn_x, self.respawn_y
                    if self.tank_blocked(self.player, self.player.x, self.player.y):
                        # 原位被占/卡墙 → 保险退回复活点
                        self.player.x, self.player.y = self._cell_center(*PLAYER_SPAWN)
                    self.player.inv = 1.5
                self.player.alive = True
                self.player.inertia = 0.0
                self.state = "PLAYING"
            return

        # ---- PLAYING：波次状态机 intro → countdown → fighting → (chapter) ----
        if self.wave_phase == "intro":
            self.intro_t -= DT                     # 章节开场大标题停留2s
            if self.intro_t <= 0:
                self.start_countdown(advance=False)
        elif self.wave_phase == "countdown":
            self.countdown -= DT                   # 3…2…1…（每秒滴答，Enter可跳过）
            n = max(1, int(math.ceil(self.countdown)))
            if n != self.last_tick:
                self.last_tick = n
                play("tick", 2, True)
            if self.countdown <= 0:
                self.wave_phase = "fighting"       # 开战：新波次"嗡"声 + 章节天色
                self.last_tick = 4
                play("wave", 2, True)
                self.chapter_idx = self.chapter_for_wave(self.wave)
                self._set_ambient()
        elif self.wave_phase == "chapter":
            self.chapter_t -= DT                   # 章节过渡大标题停留2s
            if self.chapter_t <= 0:
                self.start_countdown()
        elif self.wave_phase == "fighting":
            # --- 敌方出生：场上最多4辆（MAX_CONCURRENT），仅从屏幕上边界3个固定出生点刷新 ---
            if self.roster and len(self.enemies) < MAX_CONCURRENT:
                free = []
                for (cx, cy) in SPAWN_POINTS:
                    sx, sy = self._cell_center(cx, cy)
                    # 出生点需保持48px净空，防止出生即被堵死
                    ok = all(math.hypot(e.x - sx, e.y - sy) >= 48 for e in self.enemies)
                    if ok and math.hypot(self.player.x - sx, self.player.y - sy) >= 48:
                        free.append((sx, sy))   # 出生点被占则等待
                if free:
                    sx, sy = random.choice(free) # 随机选一个空出生点
                    kind = self.roster.pop(0)
                    e = EnemyTank(sx, sy, ENEMY_SPEC[kind], self)
                    e.stun = 0.4                                # 出生保护（0.4s不移动）
                    self.enemies.append(e)
                    self.particles += spawn_particles(sx, sy)   # 出生闪光
            self._update_enemies()
            self._update_bullets()
            # 道具
            self.items = [it for it in self.items if it.update()]
            for it in self.items:
                if math.hypot(it.x - self.player.x, it.y - self.player.y) < PICKUP_RANGE:
                    it.t = 0
                    play("pickup", 2, True)
                    self.particles += burst_particles(it.x, it.y, [(255, 215, 0)], 10, 2.0, 0.5, size=2.0)
                    self.on_kill()                       # 星星=额外击杀计数（加速升级）
            self.items = [it for it in self.items if it.t > 0]
            # 残骸计时
            for w in self.wrecks:
                w[3] -= DT
            self.wrecks = [w for w in self.wrecks if w[3] > 0]

        # 帧前坐标快照（互撞回退基准）
        for t in self.tanks():
            t.px, t.py = t.x, t.y
        self.player.update(self)
        self.resolve_tank_collisions()
        self.particles = [p for p in self.particles if p.update(DT)]
        # 清理死亡实体后，若本波全灭 → 推进波次
        self.enemies = [e for e in self.enemies if e.alive]
        if self.wave_phase == "fighting" and not self.roster and not self.enemies:
            self.wave_cleared()
        # 基地警戒（HUD状态 + 警报音）
        danger_now = any(e.alive and (e.y > LOGICAL_H * BASE_ALERT_Y or
                                      math.hypot(e.x - self.map.base_rect.centerx, e.y - self.map.base_rect.centery) < 130)
                         for e in self.enemies)
        if danger_now and not self.danger and self.danger_cd <= 0:
            play("alarm", 2, True)
            self.danger_cd = 2.0
        self.danger = danger_now
        self.danger_cd = max(0.0, self.danger_cd - DT)

    def _update_enemies(self):
        for e in self.enemies:
            if e.alive:
                e.update(self)

    def _update_bullets(self):
        for b in self.bullets:
            if not b.dead:
                b.update(self)
        self.bullets = [b for b in self.bullets if not b.dead]

    # ---------- 事件 ----------
    def handle_event(self, e):
        """输入分发：菜单选择 / 暂停防抖 / 调试键 / 跳过倒计时 / 结算重开。
        按键事件同步写入 key_state（与 get_pressed 取并集，防输入法吞键）。"""
        if e.type == pygame.QUIT:
            self.running = False
        elif e.type == pygame.VIDEORESIZE:
            self.recompute_scale()                 # 窗口自适应缩放
        elif e.type == pygame.KEYDOWN:
            self.key_state[e.key] = True           # 事件态：按下
            k = e.key
            if self.state == "MENU":
                if self.menu_page == 1:
                    # 游戏说明页：任何确认键返回主菜单
                    if k in (pygame.K_RETURN, pygame.K_ESCAPE, pygame.K_SPACE, pygame.K_j, pygame.K_BACKSPACE):
                        self.menu_page = 0
                    return
                # 主菜单：↑↓/WS 选择（0经典/1无限/2游戏说明），Enter/J/Space 确认，Esc 退出
                if k in (pygame.K_UP, pygame.K_w):
                    self.menu_idx = (self.menu_idx - 1) % 3
                elif k in (pygame.K_DOWN, pygame.K_s):
                    self.menu_idx = (self.menu_idx + 1) % 3
                elif k in (pygame.K_RETURN, pygame.K_j, pygame.K_SPACE):
                    if self.menu_idx == 2:
                        self.menu_page = 1            # 打开游戏说明
                    else:
                        self.new_game("classic" if self.menu_idx == 0 else "endless")
                elif k == pygame.K_ESCAPE:
                    self.running = False
            elif self.state == "PLAYING":
                now = time.time()
                if k == pygame.K_ESCAPE and now - self.last_esc > 0.3:   # 暂停0.3s防抖（防双触发）
                    self.last_esc = now
                    self.state = "PAUSED"
                elif k == pygame.K_RETURN and self.wave_phase in ("countdown", "intro", "chapter"):
                    # Enter：跳过倒计时/章节停留
                    self.intro_t = self.chapter_t = 0.0
                    self.countdown = 0.0
                elif k == pygame.K_i:
                    self.try_freeze()                          # I：释放冰冻全场
                elif k == pygame.K_d:
                    self.debug_on = not self.debug_on          # D：碰撞箱/FPS/调试键开关
                elif self.debug_on and k == pygame.K_n:        # N：立即结束本波（清空场上）
                    for e in self.enemies:
                        if e.alive:
                            self.particles += explosion_particles(e.x, e.y)
                            e.alive = False
                    self.roster = []
                elif self.debug_on and k == pygame.K_l:        # L：命数+1
                    self.lives += 1
            elif self.state == "PAUSED":
                now = time.time()
                if k == pygame.K_ESCAPE and now - self.last_esc > 0.3:
                    self.last_esc = now
                    self.state = "PLAYING"
            elif self.state == "UPGRADE":
                # 升级选择：1/2/3 或 ←/→ 选卡片；确认仅 Enter/空格（J为攻击键，防误触）
                if k in (pygame.K_1, pygame.K_2, pygame.K_3):
                    self.upgrade_choice = k - pygame.K_1
                elif k in (pygame.K_LEFT, pygame.K_RIGHT):
                    self.upgrade_choice = (self.upgrade_choice + (1 if k == pygame.K_RIGHT else -1)) % 3
                elif k in (pygame.K_RETURN, pygame.K_SPACE):
                    self.apply_upgrade(self.upgrade_choice)
            elif self.state in ("GAMEOVER", "VICTORY"):
                if k == pygame.K_SPACE:                        # Space：完全重置（波次/命数/成长/地图）
                    self.new_game(self.mode)
                elif k == pygame.K_ESCAPE:
                    self.state = "MENU"                        # 返回主菜单
        elif e.type == pygame.KEYUP:
            # 事件态：松开（取并集时同步释放，防止粘键）
            self.key_state.pop(e.key, None)
        elif e.type == pygame.MOUSEMOTION and self.state == "MENU" and self.menu_page == 0:
            # 主菜单：鼠标悬停即高亮选项
            mx, my = self.logical_mouse()
            for i, rc in enumerate(self.ui.menu_option_rects()):
                if rc.collidepoint(mx, my):
                    self.menu_idx = i
        elif e.type == pygame.MOUSEBUTTONDOWN and self.state == "MENU":
            mx, my = self.logical_mouse()
            if self.menu_page == 1:
                # 说明页：点击返回主菜单
                self.menu_page = 0
            else:
                # 主菜单：点击选项直接确认
                for i, rc in enumerate(self.ui.menu_option_rects()):
                    if rc.collidepoint(mx, my):
                        if i == 2:
                            self.menu_page = 1            # 打开游戏说明
                        else:
                            self.new_game("classic" if i == 0 else "endless")
                        break
        elif e.type == pygame.MOUSEBUTTONDOWN and self.state == "UPGRADE":
            # 升级界面：鼠标点卡片选中，点确认按钮应用
            mx, my = self.logical_mouse()
            for i, rc in enumerate(self.ui.upgrade_card_rects()):
                if rc.collidepoint(mx, my):
                    self.upgrade_choice = i
            if self.ui.upgrade_confirm_rect().collidepoint(mx, my):
                self.apply_upgrade(self.upgrade_choice)
        elif e.type == pygame.WINDOWFOCUSLOST:
            # 窗口失焦：get_pressed 会清空，自动暂停防止"按不动"困惑
            if self.state == "PLAYING":
                self.focus_lost = True
                self.state = "PAUSED"
        elif e.type == pygame.WINDOWFOCUSGAINED:
            if self.focus_lost and self.state == "PAUSED":
                self.focus_lost = False
                self.state = "PLAYING"                         # 点击窗口自动恢复

    # ---------- 绘制 ----------
    def draw(self):
        """渲染管线：624×624逻辑画布 → 平滑缩放至物理窗口。
        Z-Order（自下而上）：地图瓦片 → 天色调色 → 残骸 → 道具 → 敌方 → 玩家 → 子弹 → 粒子 → HUD。"""
        s = self.surf
        t = time.time()
        # --- 第0层：地图瓦片（含基地呼吸灯与"浪尖儿"水印底图） ---
        self.map.draw(s, t, self.danger)
        # --- 第0.5层：天色变化 1-5白天 → 6-10黄昏(橙黄) → 11-15黑夜(深蓝) ---
        if self.chapter_idx >= 2:
            s.blit(self.ui.night, (0, 0))
        elif self.chapter_idx >= 1:
            s.blit(self.ui.dusk, (0, 0))
        # --- 第0.7层：基地血条（长度=生命×1坦克单位，位于基地图标正中间） ---
        if self.state != "MENU":
            br = self.map.base_rect
            bw = self.base_max_hp * CELL              # 每1生命=24px（初始5单位=120px）
            bh = 8
            bar = pygame.Rect(br.centerx - bw // 2, br.centery - bh // 2, bw, bh)
            bgc = pygame.Surface((bw, bh), pygame.SRCALPHA)
            bgc.fill((0, 0, 0, 150))
            s.blit(bgc, bar)
            fill_w = int(bw * self.base_hp / self.base_max_hp)
            col = (255, 90, 70) if self.base_flash_t > 0 else (90, 225, 130)
            if fill_w > 0:
                pygame.draw.rect(s, col, (bar.x, bar.y, fill_w, bh))
            for i in range(1, self.base_max_hp):      # 坦克单位分段线
                pygame.draw.line(s, (15, 15, 22), (bar.x + i * CELL, bar.y),
                                 (bar.x + i * CELL, bar.bottom), 1)
            pygame.draw.rect(s, (255, 255, 255), bar, 1)
        # --- 第1-5层：残骸 → 道具 → 敌方 → 玩家 → 子弹 → 粒子 ---
        for w in self.wrecks:
            a = int(120 * (w[3] / WRECK_TIME))
            c = (160, 70, 70, a)
            x, y, size = w[0], w[1], w[2]
            pygame.draw.line(s, c, (x - size / 3, y - size / 3), (x + size / 3, y + size / 3), 3)
            pygame.draw.line(s, c, (x + size / 3, y - size / 3), (x - size / 3, y + size / 3), 3)
        for it in self.items:
            it.draw(s)
        if self.chapter_idx >= 2:                     # 夜间敌方发光
            glow = pygame.Surface((60, 60), pygame.SRCALPHA)
            pygame.draw.circle(glow, (255, 40, 80, 70), (30, 30), 24)
            for e in self.enemies:
                if e.alive:
                    s.blit(glow, (int(e.x - 30), int(e.y - 30)))
        for e in self.enemies:
            if e.alive:
                e.draw(s)
                if self.freeze_t > 0:
                    e.draw_ice(s)                    # 冰冻覆盖：冰块特效
        if self.state in ("PLAYING", "PAUSED", "DYING") or self.player.alive:
            self.player.draw(s)
        for b in self.bullets:
            b.draw(s)
        for p in self.particles:
            p.draw(s)
        # 冰冻蓝雾席卷全场（0.5秒）：从左向右横扫，随后敌方呈冰块状
        if self.freeze_fx_t > 0:
            fog_w = int(LOGICAL_W * (1 - self.freeze_fx_t / FREEZE_FX_TIME))
            if fog_w > 0:
                s.blit(self.ui.fog_surf, (0, 0), (0, 0, fog_w, LOGICAL_H))
        # 调试：碰撞箱(红)/子弹箱(黄)/磁吸范围(绿虚线)
        if self.debug_on:
            for e in self.enemies:
                if e.alive:
                    pygame.draw.rect(s, (255, 40, 40), e.rect(), 1)
            pygame.draw.rect(s, (255, 40, 40), self.player.rect(), 1)
            for b in self.bullets:
                pygame.draw.rect(s, (255, 220, 40), b.rect(), 1)
            pygame.draw.circle(s, (80, 255, 120), (int(self.player.x), int(self.player.y)),
                               PICKUP_RANGE, 1)
            for i in range(0, 360, 15):               # 绿虚线圆
                a0, a1 = math.radians(i), math.radians(i + 8)
                pygame.draw.line(s, (80, 255, 120),
                                 (self.player.x + math.cos(a0) * PICKUP_RANGE,
                                  self.player.y + math.sin(a0) * PICKUP_RANGE),
                                 (self.player.x + math.cos(a1) * PICKUP_RANGE,
                                  self.player.y + math.sin(a1) * PICKUP_RANGE), 1)
        # HUD（不参与震动）
        if self.state != "MENU":
            self.ui.draw_hud(s)
            self.ui.draw_overlays(s, t)
        elif self.menu_page == 1:
            self.ui.draw_help(s)
        else:
            self.ui.draw_menu(s, t)
        # 调试 FPS
        if self.debug_on:
            fps = self.clock.get_fps()
            draw_outlined_text(s, f"FPS {fps:.0f}", 16, (120, 255, 120), pos=(LOGICAL_W - 78, 50))
        # 缩放 + 震动偏移（震动不影响HUD）
        ox = oy = 0
        if self.shake_t > 0 and self.state == "PLAYING":
            ox = random.randint(-SHAKE_AMP, SHAKE_AMP)
            oy = random.randint(-SHAKE_AMP, SHAKE_AMP)
        self.screen.fill((10, 10, 18))
        if abs(self.scale - 1.0) < 0.001:
            # 1:1 显示：直接 blit，像素级清晰（默认窗口即此模式）
            self.screen.blit(s, (self.off[0] + ox, self.off[1] + oy))
        else:
            scaled = pygame.transform.smoothscale(s, (int(LOGICAL_W * self.scale), int(LOGICAL_H * self.scale)))
            self.screen.blit(scaled, (self.off[0] + ox * self.scale, self.off[1] + oy * self.scale))

    # ---------- 主循环 ----------
    def run(self):
        while self.running:
            for e in pygame.event.get():
                self.handle_event(e)
            self.update()
            self.draw()
            pygame.display.flip()
            self.clock.tick(FPS)
        pygame.quit()


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        # 自检模式：无头运行3秒验证打包/环境完整性（退出码0=正常）
        os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
        os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
        g = Game()
        g.new_game("classic")
        end = time.time() + 3.0
        while time.time() < end:
            for e in pygame.event.get():
                g.handle_event(e)
            g.update()
            g.draw()
            pygame.display.flip()
            g.clock.tick(FPS)
        pygame.quit()
        sys.exit(0)
    Game().run()
