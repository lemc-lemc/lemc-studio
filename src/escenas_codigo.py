"""An ASCII scene defined by bounded, vectorized mathematical expressions."""
import ast
import json
import operator
import os
from pathlib import Path
import re

import numpy as np
from PIL import Image, ImageDraw


NAME = 'Escena por código'
BACKGROUND_MODES = ('De la escena', 'Negro', 'Color fijo', 'Dinámico')
SIZE = (540, 960)
COLS, ROWS, CW, CH = 108, 120, 5, 8
VARS = {'t', 'u', 'i', 'r', 's', 'a', 'pi', 'tau', 'px', 'py'}
OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
       ast.Div: operator.truediv, ast.Mod: operator.mod}
FUNCTIONS = {
    'sin': (np.sin, 1), 'cos': (np.cos, 1), 'sqrt': (np.sqrt, 1), 'exp': (np.exp, 1),
    'abs': (np.abs, 1), 'floor': (np.floor, 1), 'fract': (lambda x: x-np.floor(x), 1),
    'min': (np.minimum, 2), 'max': (np.maximum, 2), 'clip': (np.clip, 3),
}
FORMULA_FIELDS = {'x': '.5', 'y': '.5', 'luz': '1', 'tono': '0'}
FIELDS = {'nombre', 'cantidad', 'inicio', 'fin', 'caracteres', 'colores', 'panel', 'trazos', *FORMULA_FIELDS}
PANEL_ROW = 18
PANEL_SPEED = 46  # Canvas pixels per second.
PANEL_WIDTH = 456
PANEL_VIEW = 110
GLOW_SIZE = (84, 150)
GLOW_X, GLOW_Y = np.meshgrid(np.linspace(0, 1, GLOW_SIZE[0], dtype=np.float32),
                             np.linspace(0, 1, GLOW_SIZE[1], dtype=np.float32))


def wrap_formula(text, columns):
    lines = []
    while len(text) > columns:
        boundary = next((pos + 1 for pos in range(columns - 1, columns // 2, -1)
                         if text[pos] in ',+-*/% '), columns)
        lines.append(text[:boundary])
        text = text[boundary:]
    return [*lines, text]


def expression(text):
    """Translate a math expression to array operations, without evaluating Python code."""
    if type(text) in (int, float):
        text = str(text)
    if not isinstance(text, str) or not text or len(text) > 400:
        raise ValueError('Usa una expresión matemática de hasta 400 caracteres.')
    try:
        parsed = ast.parse(text, mode='eval')
    except SyntaxError as error:
        raise ValueError(f'Expresión inválida «{text}».') from error

    def compile_node(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float) and abs(node.value) <= 1000000:
            return lambda env: node.value
        if isinstance(node, ast.Name) and node.id in VARS:
            return lambda env: env[node.id]
        if isinstance(node, ast.UnaryOp) and type(node.op) in (ast.UAdd, ast.USub):
            value = compile_node(node.operand)
            sign = -1 if isinstance(node.op, ast.USub) else 1
            return lambda env: sign * value(env)
        if isinstance(node, ast.BinOp) and type(node.op) in OPS:
            left, right = compile_node(node.left), compile_node(node.right)
            op = OPS[type(node.op)]
            return lambda env: op(left(env), right(env))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS:
            function, arity = FUNCTIONS[node.func.id]
            if len(node.args) == arity and not node.keywords:
                values = tuple(compile_node(arg) for arg in node.args)
                return lambda env: function(*(value(env) for value in values))
        raise ValueError(f'Operación o variable no admitida en «{text}».')

    return str(text), compile_node(parsed.body)


def color(value):
    if not isinstance(value, str) or not re.fullmatch('#[0-9A-Fa-f]{6}', value):
        raise ValueError('Los colores deben ser #RRGGBB.')
    return tuple(int(value[i:i+2], 16) for i in (1, 3, 5))


def trace_points(traces, fractions):
    """Sample independent line and cubic paths by their length on the canvas."""
    if not isinstance(traces, list) or not 1 <= len(traces) <= 24:
        raise ValueError('Indica de 1 a 24 trazos por capa.')
    curves = []
    lengths = []
    step = np.linspace(0, 1, 25)[1:, None]
    for trace in traces:
        if not isinstance(trace, list) or not 2 <= len(trace) <= 128:
            raise ValueError('Cada trazo necesita un punto inicial y de 1 a 127 segmentos.')
        points = []
        for index, segment in enumerate(trace):
            sizes = (2,) if index == 0 else (2, 6)
            if (not isinstance(segment, list) or len(segment) not in sizes
                    or any(type(value) not in (int, float) or not 0 <= value <= 1 for value in segment)):
                raise ValueError('Usa pares x, y o seis valores para una curva cúbica, todos de 0 a 1.')
            if len(segment) == 2:
                points.append(np.array([segment]))
            else:
                begin = points[-1][-1]
                control1, control2, end = np.array(segment).reshape(3, 2)
                inv = 1 - step
                points.append(inv**3 * begin + 3*inv**2*step * control1
                              + 3*inv*step**2 * control2 + step**3 * end)
        path = np.concatenate(points)
        distances = np.linalg.norm(np.diff(path, axis=0) * SIZE, axis=1)
        path = path[np.r_[True, distances > 0]]
        distance = np.r_[0, np.cumsum(distances[distances > 0])]
        if len(path) < 2:
            raise ValueError('Cada trazo necesita dos posiciones distintas.')
        curves.append((path, distance))
        lengths.append(distance[-1])

    ends = np.r_[0, np.cumsum(lengths)]
    positions = fractions * ends[-1]
    sampled = np.empty((len(fractions), 2))
    for index, (path, distance) in enumerate(curves):
        mask = (positions >= ends[index]) & (positions < ends[index+1])
        local = positions[mask] - ends[index]
        for axis in range(2):
            sampled[mask, axis] = np.interp(local, distance, path[:, axis])
    return sampled.T


def read(path):
    path = Path(path)
    if path.suffix.lower() != '.json' or path.stat().st_size > 128000:
        raise ValueError('Selecciona un JSON de escena de hasta 128 KB.')
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except (json.JSONDecodeError, UnicodeError) as error:
        raise ValueError(f'El archivo de escena no es JSON válido: {path.name}.') from error
    if (not isinstance(data, dict) or type(data.get('version')) is not int or data['version'] != 1
            or data.keys() - {'version', 'titulo', 'fondo', 'semilla', 'capas'}):
        raise ValueError('La escena necesita version = 1 y sus campos documentados.')
    layers = data.get('capas')
    if not isinstance(layers, list) or not 1 <= len(layers) <= 40:
        raise ValueError('La escena debe tener de 1 a 40 capas.')
    if not isinstance(data.get('titulo', ''), str) or len(data.get('titulo', '')) > 60:
        raise ValueError('El título de escena admite hasta 60 caracteres.')
    seed = data.get('semilla', 1)
    if type(seed) is not int or not 0 <= seed <= 2**32-1:
        raise ValueError('La semilla de la escena debe ser un entero entre 0 y 4294967295.')
    background = color(data.get('fondo', '#070b16'))
    return data, background, seed


class Layer:
    def __init__(self, data, rng):
        if not isinstance(data, dict) or data.keys() - FIELDS:
            raise ValueError('Revisa los campos de la capa de escena.')
        count = data.get('cantidad', 128)
        if type(count) is not int or not 1 <= count <= 1200:
            raise ValueError('Cada capa admite de 1 a 1200 puntos.')
        self.count = count
        self.start, self.end = data.get('inicio', 0), data.get('fin', 120)
        if (type(self.start) not in (int, float) or type(self.end) not in (int, float)
                or not 0 <= self.start < self.end <= 120):
            raise ValueError('Cada capa necesita un intervalo creciente entre 0 y 120 segundos.')
        chars = data.get('caracteres', '.:+*o@')
        if not isinstance(chars, str) or not 1 <= len(chars) <= 24 or not chars.isprintable():
            raise ValueError('Indica entre 1 y 24 caracteres imprimibles por capa.')
        self.chars = chars
        colors = data.get('colores', ['#b6d5ff'])
        if not isinstance(colors, list) or not 1 <= len(colors) <= 16:
            raise ValueError('Indica de 1 a 16 colores por capa.')
        self.colors = np.asarray([color(item) for item in colors])
        self.name = data.get('nombre', '')
        if not isinstance(self.name, str) or not all(char.isprintable() for char in self.name):
            raise ValueError('El nombre de la capa debe ser texto imprimible.')
        self.panel_fields = data.get('panel')
        if self.panel_fields is not None and (
                not isinstance(self.panel_fields, list) or len(self.panel_fields) > len(FORMULA_FIELDS)
                or any(not isinstance(key, str) or key not in data or key not in FORMULA_FIELDS
                       for key in self.panel_fields)
                or len(set(self.panel_fields)) != len(self.panel_fields)):
            raise ValueError('El panel de una capa admite x, y, luz y tono cuando existen en su JSON.')
        self.source_fields = tuple(key for key in FORMULA_FIELDS if key in data)
        self.panel_count = data.get('cantidad')
        i = np.arange(count)
        u = i / count
        defaults = FORMULA_FIELDS
        px = py = .5
        if 'trazos' in data:
            px, py = trace_points(data['trazos'], u)
            defaults = FORMULA_FIELDS | {'x': 'px', 'y': 'py'}
        self.expressions = {key: expression(data.get(key, fallback)) for key, fallback in defaults.items()}
        self.env = dict(i=i, u=u, r=rng.random(count), s=rng.random(count),
                        a=np.pi*2*u, pi=np.pi, tau=np.pi*2, px=px, py=py)

    def points(self, time):
        env = {**self.env, 't': time - self.start}
        with np.errstate(all='ignore'):
            return tuple(np.broadcast_to(fn(env), (self.count,)) for _, fn in self.expressions.values())


class Scene:
    def __init__(self, path, font, glyph_atlas, panel_speed=PANEL_SPEED):
        data, self.background, seed = read(path)
        self.filename = Path(path).name
        rng = np.random.default_rng(seed)
        self.layers = [Layer(layer, rng) for layer in data['capas']]
        if sum(layer.count for layer in self.layers) > 10000:
            raise ValueError('La escena admite hasta 10000 puntos entre todas sus capas.')
        chars = ''.join(dict.fromkeys(' ' + ''.join(layer.chars for layer in self.layers)))
        self.atlas = glyph_atlas(font('consola.ttf', 8), chars, CW, CH)
        for layer in self.layers:
            layer.indices = np.array([chars.index(char) for char in layer.chars])
        self.heading = font('consola.ttf', 16)
        self.code = font('consola.ttf', 14)
        self.signature = font('seguisym.ttf' if os.name == 'nt' else 'georgia.ttf', 21)
        columns = int(446 / max(self.code.getlength('M'), self.code.getlength('0')))
        has_selection = any(layer.panel_fields is not None for layer in self.layers)
        blocks = []
        for number, layer in enumerate(self.layers, 1):
            if has_selection and not layer.panel_fields:
                continue
            keys = dict.fromkeys([*(layer.panel_fields or ()), *layer.source_fields])
            if not keys:
                continue
            rows = [(True, (layer.name or f'Capa {number}')[:48])]
            for key in keys:
                formula = layer.expressions[key][0]
                rows.extend((False, line) for line in wrap_formula(f'{key} = {formula}', columns))
            if layer.panel_count is not None:
                rows.append((False, f'cantidad = {layer.panel_count}'))
            rows.append((False, ''))
            blocks.append((layer, rows))
        self.panel_speed = panel_speed
        self.panel_rows = self.build_panel_rows(blocks, panel_speed)
        self.panel_masks = {}
        for _, line in set(self.panel_rows):
            if line:
                mask = Image.new('L', (PANEL_WIDTH, PANEL_ROW))
                ImageDraw.Draw(mask).text((0, 0), line, font=self.code, fill=255)
                self.panel_masks[line] = mask
        # Sample palette in a fixed window so scrubbing and sequential export agree.
        palette = np.asarray([self.frame_cells(i/4, palette_only=True) for i in range(481)])
        padded = np.pad(palette, ((2, 2), (0, 0)), mode='edge')
        self.palette = sum(padded[offset:offset+len(palette)] for offset in range(5)) / 5

    def frame_cells(self, time, palette_only=False):
        if not palette_only:
            pixels = np.zeros((ROWS*COLS, 3), dtype=np.uint8)
            glyph = np.zeros(ROWS*COLS, dtype=np.intp)
        palette_sum = np.zeros(3)
        weight = 0.
        for layer in self.layers:
            if not layer.start <= time < layer.end:
                continue
            x, y, intensity, tone = layer.points(time)
            visible = (np.isfinite(x)&np.isfinite(y)&np.isfinite(intensity)&np.isfinite(tone)
                       &(0<=x)&(x<1)&(0<=y)&(y<1)&(intensity>.012))
            light = np.clip(intensity[visible], 0, 1)
            colors = layer.colors[np.clip(tone[visible], 0, len(layer.colors)-1).astype(np.intp)]
            weighted = colors * light[:, None]
            if palette_only:
                palette_sum += weighted.sum(axis=0)
                weight += light.sum()
            else:
                pos = (y[visible]*ROWS).astype(np.intp)*COLS + (x[visible]*COLS).astype(np.intp)
                np.maximum.at(pixels, pos, weighted.astype(np.uint8))
                glyph[pos] = layer.indices[np.minimum((light*len(layer.indices)).astype(np.intp), len(layer.indices)-1)]
        if palette_only:
            return palette_sum / weight if weight else np.asarray((116,116,116))
        return pixels.reshape(ROWS,COLS,3), glyph.reshape(ROWS,COLS)

    @staticmethod
    def build_panel_rows(blocks, speed):
        if not blocks:
            return []
        rows = []
        last = -1
        while len(rows)*PANEL_ROW < 120*speed + PANEL_VIEW:
            time = len(rows)*PANEL_ROW/speed + .45
            start = (last+1) % len(blocks)
            order = (*range(start,len(blocks)), *range(start))
            last = next((i for i in order if blocks[i][0].start <= time < blocks[i][0].end), start)
            rows.extend(blocks[last][1])
        return rows

    def tint_at(self, time):
        position = min(max(4*time, 0), len(self.palette)-1)
        before = int(position)
        after = min(before+1, len(self.palette)-1)
        return self.palette[before] + (position-before)*(self.palette[after]-self.palette[before])

    def background_frame(self, time, settings):
        mode = settings['fondo_escena_codigo']
        if mode == 'Negro':
            return Image.new('RGB', SIZE, (0,0,0))
        if mode == 'Color fijo':
            return Image.new('RGB', SIZE, settings['color_escena_codigo'])
        if mode != 'Dinámico':
            return Image.new('RGB', SIZE, self.background)
        strength = settings['intensidad_fondo_codigo']/100
        tint = self.tint_at(time)
        tint = tint / max(1, float(tint.max()))
        cx = .48+.18*np.sin(.32*time)
        cy = .43+.17*np.sin(.23*time+1.1)
        falloff = np.exp(-((GLOW_X-cx)/.46)**2 - ((GLOW_Y-cy)/.36)**2)
        colors = 4 + 45*strength*falloff[..., None]*tint
        return Image.fromarray(colors.astype(np.uint8)).resize(SIZE, Image.Resampling.BILINEAR)

    def panel(self, image, time, settings):
        if not self.panel_rows:
            return
        tint = self.tint_at(time) if settings['panel_reactivo'] else np.asarray((103,155,219))
        accent = tuple(np.clip(tint*.78+65, 0, 255).astype(int))
        base = tuple((tint*.16+10).astype(int))
        height = PANEL_VIEW + 48
        overlay = Image.new('RGBA', (480, height))
        draw = ImageDraw.Draw(overlay)
        opacity = round(settings['opacidad_panel'] * 2.55)
        draw.rounded_rectangle((0,0,479,height-1), radius=8, fill=(*base, opacity), outline=(*accent, 207))
        draw.text((12, 8), self.filename[:35], font=self.heading, fill=(*accent,255))
        draw.text((466, 9), f'{time:05.2f}s', anchor='ra', font=self.code, fill='#edf2f9')
        draw.line((12, 33, 467, 33), fill=(*accent, 80))
        ink = Image.new('RGBA', (PANEL_WIDTH, PANEL_VIEW+1))
        offset = time*self.panel_speed - 8
        whole = int(np.floor(offset))
        first = max(0, whole//PANEL_ROW)
        last = (whole+PANEL_VIEW)//PANEL_ROW + 1
        for row, (heading, line) in enumerate(self.panel_rows[first:last], first):
            if line:
                top = row*PANEL_ROW - whole
                color = (*accent,255) if heading else '#edf2f9'
                ink.paste(color, (0,top,PANEL_WIDTH,top+PANEL_ROW), self.panel_masks[line])
        ink = ink.transform((PANEL_WIDTH,PANEL_VIEW), Image.Transform.AFFINE, (1,0,0,0,1,offset-whole),
                            resample=Image.Resampling.BILINEAR)
        overlay.alpha_composite(ink, (13, 39))
        image.paste(overlay, (19,910-height), overlay)

    def frame(self, time, settings):
        ink, glyph = self.frame_cells(time)
        mask = self.atlas[glyph].transpose(0,2,1,3).reshape(SIZE[1],SIZE[0])
        color_image = Image.fromarray(ink).resize(SIZE, Image.Resampling.NEAREST)
        foreground = self.background_frame(time, settings)
        foreground.paste(color_image, (0,0), Image.fromarray(mask))
        if not settings['solo_video']:
            if settings['firma_ascii']:
                ImageDraw.Draw(foreground).text((31, 40), settings['firma_ascii'], font=self.signature,
                                               anchor='lm', fill='#e2d4b5', stroke_width=1, stroke_fill='#131822')
            if settings['codigo']:
                self.panel(foreground, time, settings)
        return foreground
