"""Copia selectiva de carpetas.

Muestra el árbol de carpetas del origen con casillas y tamaños, desmarca
automáticamente lo pesado (nubes de puntos, DEMs, ortofotos) y copia el
resto al destino. Reanuda: no vuelve a copiar archivos iguales que ya existen.
Deja un registro CSV con todo lo copiado y lo excluido.
"""
import csv
import json
import os
import queue
import re
import shutil
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

VERSION = '1.1'

# Extensiones por categoría pesada; las marcadas por defecto se excluyen.
CATEGORIAS = [
    ('Nubes de puntos (.las .laz .e57 .rcp…)', True,
     '.las .laz .e57 .ply .pts .ptx .xyz .rcp .rcs .pcd .lgs .fls .zfs'),
    ('DEM / ortofotos / raster (.tif .ecw .jp2…)', True,
     '.tif .tiff .ecw .jp2 .sid .img .asc .dem .vrt .ovr .bil .dt2 .kea'),
    ('Modelos 3D / fotogrametría (.obj .osgb .psx…)', False,
     '.obj .fbx .osgb .3mx .slpk .psx .psz .nvm .3dm .i3s'),
    ('Video (.mp4 .mov…)', False, '.mp4 .mov .avi .mkv .mts .m4v'),
]

# Nombres de carpeta que se desmarcan solos al analizar (el usuario puede volver a marcarlas).
PALABRAS_CARPETA = {
    'nube', 'nubes', 'ortofoto', 'ortofotos', 'orto', 'ortomosaico', 'ortomosaicos',
    'dem', 'dems', 'dsm', 'dtm', 'mde', 'mdt', 'lidar', 'laz', 'raster',
}
# «las» también es artículo («Plan de las obras»): solo cuenta como nube si el resto
# del nombre son números o estas palabras («01.LAS», «Archivos LAS 260902»).
ACOMPANAN_LAS = {'archivo', 'archivos', 'formato', 'dron', 'drone', 'vuelo', 'topografia', 'topografía'}
FRASES_CARPETA = ('nube de punto', 'nubes de punto', 'point cloud', 'pointcloud', 'ortofoto', 'ortomosaico')

SI, NO, MIX = '☑', '☐', '◩'


def lp(path):
    """Ruta larga de Windows (>260 caracteres)."""
    if os.name != 'nt':
        return path
    path = os.path.abspath(path)
    if path.startswith('\\\\?\\'):
        return path
    if path.startswith('\\\\'):
        return '\\\\?\\UNC\\' + path[2:]
    return '\\\\?\\' + path


def fmt(n):
    for u in ('B', 'KB', 'MB', 'GB'):
        if n < 1024:
            return f'{n:.0f} {u}' if u == 'B' else f'{n:.1f} {u}'.replace('.', ',')
        n /= 1024
    return f'{n:.2f} TB'.replace('.', ',')


def sistema_archivos(ruta):
    """NTFS, exFAT, FAT32… del disco de destino (solo Windows)."""
    if os.name != 'nt':
        return ''
    try:
        import ctypes
        raiz = os.path.splitdrive(os.path.abspath(ruta))[0] + os.sep
        buf = ctypes.create_unicode_buffer(64)
        ok = ctypes.windll.kernel32.GetVolumeInformationW(raiz, None, 0, None, None, None, buf, 64)
        return buf.value if ok else ''
    except Exception:
        return ''


LIMITE_FAT32 = 4 * 1024 ** 3 - 1


def carpeta_pesada(nombre):
    low = nombre.lower()
    if any(f in low for f in FRASES_CARPETA):
        return True
    palabras = [t for t in re.split(r'[^a-z0-9áéíóúñ]+', low) if t]
    if any(t in PALABRAS_CARPETA for t in palabras):
        return True
    return 'las' in palabras and all(t == 'las' or t.isdigit() or t in ACOMPANAN_LAS for t in palabras)


class Nodo:
    __slots__ = ('ruta', 'rel', 'nombre', 'padre', 'hijos', 'archivos', 'marcado', 'nota', 'iid', 'tot', 'sel', 'nsel', 'ntot')

    def __init__(self, ruta, rel, nombre, padre):
        self.ruta, self.rel, self.nombre, self.padre = ruta, rel, nombre, padre
        self.hijos = []
        self.archivos = []  # (nombre, tamaño, mtime)
        self.marcado = True
        self.nota = ''
        self.iid = None
        self.tot = self.sel = self.nsel = self.ntot = 0


def escanear(raiz, avance, cancelar):
    errores = []
    root = Nodo(raiz, '', os.path.basename(raiz.rstrip('\\/')) or raiz, None)
    pila = [root]
    n = 0
    while pila:
        if cancelar.is_set():
            return None, errores
        nodo = pila.pop()
        try:
            with os.scandir(lp(nodo.ruta)) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            if e.name in ('System Volume Information', '$RECYCLE.BIN'):
                                continue
                            h = Nodo(os.path.join(nodo.ruta, e.name), os.path.join(nodo.rel, e.name), e.name, nodo)
                            nodo.hijos.append(h)
                            pila.append(h)
                        elif e.is_file(follow_symlinks=False):
                            st = e.stat(follow_symlinks=False)
                            nodo.archivos.append((e.name, st.st_size, st.st_mtime))
                            n += 1
                    except OSError as ex:
                        errores.append(f'{e.path}: {ex}')
        except OSError as ex:
            errores.append(f'{nodo.ruta}: {ex}')
        if n % 500 < 50:
            avance(f'Analizando… {n:,} archivos'.replace(',', '.'))
    for nodo in iterar(root):
        nodo.hijos.sort(key=lambda x: x.nombre.lower())
    return root, errores


def iterar(nodo):
    pila = [nodo]
    while pila:
        x = pila.pop()
        yield x
        pila.extend(reversed(x.hijos))


class App:
    def __init__(self, tk_root):
        self.w = tk_root
        self.w.title(f'Copia selectiva {VERSION}')
        self.w.geometry('1100x720')
        self.raiz = None
        self.q = queue.Queue()
        self.cancelar = threading.Event()
        self.trabajando = False
        self.por_iid = {}

        st = ttk.Style()
        try:
            st.theme_use('vista')
        except tk.TclError:
            pass
        st.configure('Treeview', rowheight=24)

        top = ttk.Frame(self.w, padding=8)
        top.pack(fill='x')
        self.origen = tk.StringVar()
        self.destino = tk.StringVar()
        for fila, (txt, var) in enumerate((('Origen', self.origen), ('Destino', self.destino))):
            ttk.Label(top, text=txt, width=8).grid(row=fila, column=0, sticky='w', pady=2)
            ttk.Entry(top, textvariable=var).grid(row=fila, column=1, sticky='ew', padx=4)
            ttk.Button(top, text='Elegir…', command=lambda v=var: self.elegir(v)).grid(row=fila, column=2)
        self.btn_analizar = ttk.Button(top, text='Analizar origen', command=self.analizar)
        self.btn_analizar.grid(row=0, column=3, rowspan=2, padx=(8, 0), sticky='ns')
        top.columnconfigure(1, weight=1)

        reglas = ttk.LabelFrame(self.w, text='Excluir siempre estos tipos de archivo (en cualquier carpeta)', padding=8)
        reglas.pack(fill='x', padx=8)
        self.cat_vars = []
        for i, (txt, defecto, _) in enumerate(CATEGORIAS):
            v = tk.BooleanVar(value=defecto)
            self.cat_vars.append(v)
            ttk.Checkbutton(reglas, text=txt, variable=v, command=self.recalcular).grid(row=i // 2, column=i % 2, sticky='w', padx=(0, 24))
        fila = (len(CATEGORIAS) + 1) // 2
        f2 = ttk.Frame(reglas)
        f2.grid(row=fila, column=0, columnspan=2, sticky='w', pady=(4, 0))
        self.max_on = tk.BooleanVar(value=False)
        self.max_mb = tk.StringVar(value='1000')
        ttk.Checkbutton(f2, text='Archivos mayores a', variable=self.max_on, command=self.recalcular).pack(side='left')
        sp = ttk.Spinbox(f2, from_=10, to=100000, increment=100, width=8, textvariable=self.max_mb, command=self.recalcular)
        sp.pack(side='left', padx=4)
        sp.bind('<KeyRelease>', lambda e: self.recalcular())
        ttk.Label(f2, text='MB').pack(side='left')
        self.extra = tk.StringVar()
        ttk.Label(f2, text='   Otras extensiones:').pack(side='left')
        ent = ttk.Entry(f2, textvariable=self.extra, width=30)
        ent.pack(side='left', padx=4)
        ent.bind('<KeyRelease>', lambda e: self.recalcular())
        ttk.Label(f2, text='(ej: .dwg .bak)', foreground='#666').pack(side='left')
        self.auto_nombre = tk.BooleanVar(value=True)
        ttk.Checkbutton(reglas, text='Al analizar, desmarcar carpetas con nombre de nube / ortofoto / DEM / LiDAR', variable=self.auto_nombre).grid(row=fila + 1, column=0, columnspan=2, sticky='w', pady=(4, 0))

        mid = ttk.Frame(self.w, padding=(8, 8, 8, 0))
        mid.pack(fill='both', expand=True)
        ttk.Label(mid, text='Clic en el nombre para marcar o desmarcar la carpeta y todo lo que contiene. '
                  '◩ = parcialmente marcada.', foreground='#444').pack(anchor='w', pady=(0, 4))
        cols = ('sel', 'tot', 'n', 'nota')
        self.tree = ttk.Treeview(mid, columns=cols, selectmode='browse')
        self.tree.heading('#0', text='Carpeta')
        self.tree.heading('sel', text='Se copia')
        self.tree.heading('tot', text='Tamaño total')
        self.tree.heading('n', text='Archivos')
        self.tree.heading('nota', text='Nota')
        self.tree.column('#0', width=430)
        for c, wd in (('sel', 100), ('tot', 100), ('n', 80), ('nota', 300)):
            self.tree.column(c, width=wd, anchor='e' if c != 'nota' else 'w', stretch=c == 'nota')
        self.tree.tag_configure('off', foreground='#999')
        self.tree.tag_configure('auto', foreground='#b05000')
        vs = ttk.Scrollbar(mid, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=vs.set)
        self.tree.pack(side='left', fill='both', expand=True)
        vs.pack(side='left', fill='y')
        self.tree.bind('<Button-1>', self.clic)
        self.tree.bind('<space>', lambda e: self.alternar(self.tree.focus()))

        bot = ttk.Frame(self.w, padding=8)
        bot.pack(fill='x')
        self.resumen = tk.StringVar(value='Elige el origen y presiona «Analizar origen».')
        ttk.Label(bot, textvariable=self.resumen, font=('Segoe UI', 10, 'bold')).pack(anchor='w')
        self.nota_excl = tk.BooleanVar(value=True)
        ttk.Checkbutton(bot, text='Dejar un archivo _EXCLUIDO_DE_LA_COPIA.txt en cada carpeta excluida (qué había y cuánto pesaba)', variable=self.nota_excl).pack(anchor='w', pady=(4, 0))
        fb = ttk.Frame(bot)
        fb.pack(fill='x', pady=(6, 0))
        ttk.Button(fb, text='Guardar selección…', command=self.guardar_sel).pack(side='left')
        ttk.Button(fb, text='Cargar selección…', command=self.cargar_sel).pack(side='left', padx=4)
        ttk.Button(fb, text='Marcar todo', command=lambda: self.todo(True)).pack(side='left', padx=(16, 0))
        ttk.Button(fb, text='Desmarcar todo', command=lambda: self.todo(False)).pack(side='left', padx=4)
        self.btn_copiar = ttk.Button(fb, text='Copiar', command=self.copiar)
        self.btn_copiar.pack(side='right')
        self.btn_cancel = ttk.Button(fb, text='Cancelar', command=self.cancel, state='disabled')
        self.btn_cancel.pack(side='right', padx=4)
        self.prog = ttk.Progressbar(bot, mode='determinate', maximum=1000)
        self.prog.pack(fill='x', pady=(6, 0))
        self.estado = tk.StringVar()
        ttk.Label(bot, textvariable=self.estado, foreground='#444').pack(anchor='w')

        self.w.after(100, self.bombear)

    # ---------- reglas ----------

    def ext_excluidas(self):
        ex = set()
        for v, (_, _, exts) in zip(self.cat_vars, CATEGORIAS):
            if v.get():
                ex.update(exts.split())
        for e in self.extra.get().replace(',', ' ').split():
            ex.add(e.lower() if e.startswith('.') else '.' + e.lower())
        return ex

    def limite(self):
        if not self.max_on.get():
            return None
        try:
            return float(self.max_mb.get().replace(',', '.')) * 1024 * 1024
        except ValueError:
            return None

    def motivo_archivo(self, nombre, tam, ex, lim):
        if os.path.splitext(nombre)[1].lower() in ex:
            return 'EXCLUIDO_TIPO'
        if lim is not None and tam > lim:
            return 'EXCLUIDO_TAMANO'
        return None

    # ---------- árbol ----------

    def elegir(self, var):
        d = filedialog.askdirectory(initialdir=var.get() or None)
        if d:
            var.set(os.path.normpath(d))

    def analizar(self):
        src = os.path.normpath(self.origen.get().strip() or '.')
        self.origen.set(src)
        if not os.path.isdir(src):
            messagebox.showerror('Origen', 'La carpeta de origen no existe.')
            return
        self.ocupado(True)
        self.cancelar.clear()

        def tarea():
            raiz, err = escanear(src, lambda m: self.q.put(('estado', m)), self.cancelar)
            self.q.put(('escaneado', (raiz, err)))
        threading.Thread(target=tarea, daemon=True).start()

    def poblar(self, raiz, errores):
        self.raiz = raiz
        self.tree.delete(*self.tree.get_children())
        self.por_iid.clear()
        if self.auto_nombre.get():
            for n in iterar(raiz):
                if n is not raiz and n.marcado and carpeta_pesada(n.nombre):
                    for d in iterar(n):
                        d.marcado = False
                    n.nota = 'Desmarcada por nombre'
        for n in iterar(raiz):
            padre = n.padre.iid if n.padre else ''
            n.iid = self.tree.insert(padre, 'end', text=n.nombre, open=n is raiz)
            self.por_iid[n.iid] = n
        self.recalcular()
        msg = f'Análisis listo: {raiz.ntot:,}'.replace(',', '.') + f' archivos, {fmt(raiz.tot)}.'
        if errores:
            msg += f' {len(errores)} rutas no se pudieron leer.'
        self.estado.set(msg)

    def recalcular(self):
        if not self.raiz:
            return
        ex, lim = self.ext_excluidas(), self.limite()

        def calc(n):
            tot = sel = nsel = ntot = 0
            pesado = {}
            for nombre, tam, _ in n.archivos:
                tot += tam
                ntot += 1
                m = self.motivo_archivo(nombre, tam, ex, lim)
                if m:
                    e = os.path.splitext(nombre)[1].lower() or '(sin ext.)'
                    pesado[e] = pesado.get(e, 0) + tam
                elif n.marcado:
                    sel += tam
                    nsel += 1
            todos, ninguno = n.marcado, not n.marcado
            for h in n.hijos:
                a, b, c, d, hp, ht, hn = calc(h)
                tot += a; sel += b; nsel += c; ntot += d
                for k, v in hp.items():
                    pesado[k] = pesado.get(k, 0) + v
                todos &= ht
                ninguno &= hn
            n.tot, n.sel, n.nsel, n.ntot = tot, sel, nsel, ntot
            caja = SI if todos else NO if ninguno else MIX
            nota = n.nota if not n.marcado and n.nota else ''
            if pesado:
                top = sorted(pesado.items(), key=lambda kv: -kv[1])[:3]
                txt = 'excluye ' + ', '.join(f'{k} {fmt(v)}' for k, v in top)
                nota = f'{nota} · {txt}' if nota else txt
            tags = ('off',) if ninguno else ('auto',) if (n.nota and not n.marcado) else ()
            self.tree.item(n.iid, text=f'{caja}  {n.nombre}', tags=tags,
                           values=(fmt(sel), fmt(tot), f'{ntot:,}'.replace(',', '.'), nota))
            return tot, sel, nsel, ntot, pesado, todos, ninguno

        sys.setrecursionlimit(max(10000, sys.getrecursionlimit()))
        calc(self.raiz)
        r = self.raiz
        libre = ''
        dst = self.destino.get().strip()
        if dst:
            try:
                base = dst
                while not os.path.exists(base) and os.path.dirname(base) != base:
                    base = os.path.dirname(base)
                du = shutil.disk_usage(base)
                libre = f' · Espacio libre en destino: {fmt(du.free)}'
                if du.free < r.sel:
                    libre += '  ⚠ NO ALCANZA: desmarca carpetas y copia en varios viajes'
                if sistema_archivos(base).upper().startswith('FAT'):
                    grandes = sum(1 for n in iterar(r) if n.marcado for _, t, _ in n.archivos if t > LIMITE_FAT32)
                    if grandes:
                        libre += f'  ⚠ El pendrive es FAT32: {grandes} archivo(s) de más de 4 GB no caben (se omitirán)'
            except OSError:
                pass
        miles = lambda x: f'{x:,}'.replace(',', '.')
        self.resumen.set(f'Se copiarán {miles(r.nsel)} de {miles(r.ntot)} archivos · {fmt(r.sel)} de {fmt(r.tot)}' + libre)

    def clic(self, ev):
        if self.trabajando:
            return
        if self.tree.identify_region(ev.x, ev.y) != 'tree':
            return
        if 'indicator' in self.tree.identify_element(ev.x, ev.y):
            return  # flecha de expandir
        self.alternar(self.tree.identify_row(ev.y))

    def alternar(self, iid):
        n = self.por_iid.get(iid)
        if not n:
            return
        nuevo = not all(d.marcado for d in iterar(n))
        for d in iterar(n):
            d.marcado = nuevo
            if nuevo:
                d.nota = ''
        self.recalcular()

    def todo(self, val):
        if self.raiz:
            for d in iterar(self.raiz):
                d.marcado = val
                d.nota = ''
            self.recalcular()

    # ---------- selección guardada ----------

    def guardar_sel(self):
        if not self.raiz:
            return
        p = filedialog.asksaveasfilename(defaultextension='.json', filetypes=[('Selección', '*.json')], initialfile='seleccion_copia.json')
        if not p:
            return
        data = {
            'origen': self.origen.get(), 'destino': self.destino.get(),
            'desmarcadas': [n.rel for n in iterar(self.raiz) if not n.marcado],
            'categorias': [v.get() for v in self.cat_vars],
            'max_on': self.max_on.get(), 'max_mb': self.max_mb.get(), 'extra': self.extra.get(),
        }
        with open(p, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        self.estado.set(f'Selección guardada en {p}')

    def cargar_sel(self):
        p = filedialog.askopenfilename(filetypes=[('Selección', '*.json')])
        if not p:
            return
        with open(p, encoding='utf-8') as f:
            data = json.load(f)
        for v, val in zip(self.cat_vars, data.get('categorias', [])):
            v.set(val)
        self.max_on.set(data.get('max_on', False))
        self.max_mb.set(data.get('max_mb', '1000'))
        self.extra.set(data.get('extra', ''))
        if data.get('destino'):
            self.destino.set(data['destino'])
        if not self.raiz or os.path.normcase(self.raiz.ruta) != os.path.normcase(data.get('origen', '')):
            self.origen.set(data.get('origen', ''))
            messagebox.showinfo('Cargar selección', 'Presiona «Analizar origen» y luego vuelve a cargar la selección para aplicar las carpetas.')
            return
        fuera = set(data.get('desmarcadas', []))
        for n in iterar(self.raiz):
            n.marcado = n.rel not in fuera
            n.nota = ''
        self.recalcular()
        self.estado.set(f'Selección cargada: {len(fuera)} carpetas desmarcadas.')

    # ---------- copia ----------

    def copiar(self):
        if not self.raiz:
            messagebox.showinfo('Copiar', 'Primero analiza el origen.')
            return
        dst = self.destino.get().strip()
        if not dst:
            messagebox.showerror('Destino', 'Elige la carpeta de destino.')
            return
        src = self.raiz.ruta
        a, b = os.path.normcase(os.path.abspath(src)), os.path.normcase(os.path.abspath(dst))
        if a == b or b.startswith(a.rstrip('\\') + os.sep):
            messagebox.showerror('Destino', 'El destino no puede estar dentro del origen.')
            return
        self.recalcular()
        if not messagebox.askyesno('Copiar', f'Se copiará el CONTENIDO de\n{src}\n\na\n{dst}\n\n{self.resumen.get()}\n\n'
                                   'Los archivos que ya existan iguales se omiten. Nada se borra en el destino.\n¿Continuar?'):
            return
        self.ocupado(True)
        self.cancelar.clear()
        ex, lim, nota = self.ext_excluidas(), self.limite(), self.nota_excl.get()
        threading.Thread(target=self.tarea_copia, args=(src, dst, ex, lim, nota), daemon=True).start()

    def tarea_copia(self, src, dst, ex, lim, nota):
        os.makedirs(lp(dst), exist_ok=True)
        fat = sistema_archivos(dst).upper().startswith('FAT')
        log_path = os.path.join(dst, time.strftime('_COPIA_LOG_%Y%m%d_%H%M%S.csv'))
        total = self.raiz.sel or 1
        hecho = 0
        cont = {'COPIADO': 0, 'OMITIDO_EXISTE': 0, 'EXCLUIDO_CARPETA': 0, 'EXCLUIDO_TIPO': 0, 'EXCLUIDO_TAMANO': 0, 'ERROR': 0}
        t0 = time.time()
        with open(lp(log_path), 'w', newline='', encoding='utf-8-sig') as flog:
            log = csv.writer(flog, delimiter=';')
            log.writerow(['accion', 'ruta_origen', 'ruta_destino', 'bytes', 'detalle'])
            for n in iterar(self.raiz):
                if self.cancelar.is_set():
                    break
                ddir = os.path.join(dst, n.rel)
                if not n.marcado:
                    for nombre, tam, _ in n.archivos:
                        log.writerow(['EXCLUIDO_CARPETA', os.path.join(n.ruta, nombre), '', tam, ''])
                        cont['EXCLUIDO_CARPETA'] += 1
                    if nota and (n.padre is None or n.padre.marcado):
                        self.nota_excluida(n, ddir)
                    continue
                if n.archivos or not n.hijos:
                    os.makedirs(lp(ddir), exist_ok=True)
                for nombre, tam, mt in n.archivos:
                    if self.cancelar.is_set():
                        break
                    s, d = os.path.join(n.ruta, nombre), os.path.join(ddir, nombre)
                    m = self.motivo_archivo(nombre, tam, ex, lim)
                    if not m and fat and tam > LIMITE_FAT32:
                        m = 'EXCLUIDO_TAMANO'
                    if m:
                        log.writerow([m, s, '', tam, 'mayor a 4 GB en pendrive FAT32' if fat and tam > LIMITE_FAT32 else ''])
                        cont[m] += 1
                        continue
                    try:
                        st = os.stat(lp(d))
                        if st.st_size == tam and abs(st.st_mtime - mt) < 2.1:
                            hecho += tam
                            log.writerow(['OMITIDO_EXISTE', s, d, tam, ''])
                            cont['OMITIDO_EXISTE'] += 1
                            continue
                    except OSError:
                        pass
                    try:
                        hecho = self.copiar_archivo(s, d, hecho, total, t0)
                        log.writerow(['COPIADO', s, d, tam, ''])
                        cont['COPIADO'] += 1
                    except Exception as e:  # sigue con el resto
                        log.writerow(['ERROR', s, d, tam, str(e)])
                        cont['ERROR'] += 1
                        try:
                            if os.path.exists(lp(d)) and os.path.getsize(lp(d)) != tam:
                                os.remove(lp(d))  # no dejar copias a medias
                        except OSError:
                            pass
        self.q.put(('fin', (cont, log_path, self.cancelar.is_set(), time.time() - t0)))

    def copiar_archivo(self, s, d, hecho, total, t0):
        tmp = d + '.copiando'
        with open(lp(s), 'rb') as fi, open(lp(tmp), 'wb') as fo:
            while True:
                if self.cancelar.is_set():
                    raise InterruptedError('cancelado')
                buf = fi.read(8 * 1024 * 1024)
                if not buf:
                    break
                fo.write(buf)
                hecho += len(buf)
                vel = hecho / max(time.time() - t0, 0.1)
                self.q.put(('prog', (hecho / total, f'{fmt(hecho)} de {fmt(total)} · {fmt(vel)}/s · {s}')))
        shutil.copystat(lp(s), lp(tmp))
        os.replace(lp(tmp), lp(d))
        return hecho

    def nota_excluida(self, n, ddir):
        try:
            os.makedirs(lp(ddir), exist_ok=True)
            subs = list(iterar(n))
            nf = sum(len(x.archivos) for x in subs)
            ext = {}
            for x in subs:
                for nombre, tam, _ in x.archivos:
                    e = os.path.splitext(nombre)[1].lower() or '(sin ext.)'
                    ext[e] = ext.get(e, 0) + tam
            lineas = [
                'Esta carpeta se excluyó de la copia (Copia selectiva).',
                f'Origen: {n.ruta}',
                f'Fecha: {time.strftime("%Y-%m-%d %H:%M")}',
                f'Contenido original: {nf} archivo(s), {len(subs) - 1} subcarpeta(s), {fmt(n.tot)}',
                '', 'Por tipo de archivo:',
            ] + [f'  {k:12} {fmt(v)}' for k, v in sorted(ext.items(), key=lambda kv: -kv[1])]
            with open(lp(os.path.join(ddir, '_EXCLUIDO_DE_LA_COPIA.txt')), 'w', encoding='utf-8') as f:
                f.write('\n'.join(lineas) + '\n')
        except OSError:
            pass

    # ---------- utilidades UI ----------

    def cancel(self):
        self.cancelar.set()
        self.estado.set('Cancelando…')

    def ocupado(self, si):
        self.trabajando = si
        for b in (self.btn_analizar, self.btn_copiar):
            b.configure(state='disabled' if si else 'normal')
        self.btn_cancel.configure(state='normal' if si else 'disabled')
        if not si:
            self.prog['value'] = 0

    def bombear(self):
        try:
            while True:
                tipo, dato = self.q.get_nowait()
                if tipo == 'estado':
                    self.estado.set(dato)
                elif tipo == 'escaneado':
                    self.ocupado(False)
                    raiz, err = dato
                    if raiz:
                        self.poblar(raiz, err)
                    else:
                        self.estado.set('Análisis cancelado.')
                elif tipo == 'prog':
                    self.prog['value'] = dato[0] * 1000
                    self.estado.set(dato[1])
                elif tipo == 'fin':
                    cont, log_path, cancelado, seg = dato
                    self.ocupado(False)
                    txt = (f'{"Copia CANCELADA" if cancelado else "Copia terminada"} en {seg / 60:.1f} min.\n\n'
                           f'Copiados: {cont["COPIADO"]}\nYa existían: {cont["OMITIDO_EXISTE"]}\n'
                           f'Excluidos por carpeta: {cont["EXCLUIDO_CARPETA"]}\nExcluidos por tipo: {cont["EXCLUIDO_TIPO"]}\n'
                           f'Excluidos por tamaño: {cont["EXCLUIDO_TAMANO"]}\nErrores: {cont["ERROR"]}\n\nRegistro: {log_path}')
                    self.estado.set(txt.replace('\n\n', ' · ').replace('\n', ' · '))
                    (messagebox.showwarning if cont['ERROR'] or cancelado else messagebox.showinfo)('Copia selectiva', txt)
        except queue.Empty:
            pass
        self.w.after(100, self.bombear)


def main():
    if os.name == 'nt':
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root = tk.Tk()
    app = App(root)
    if len(sys.argv) > 1:
        app.origen.set(sys.argv[1])
    if len(sys.argv) > 2:
        app.destino.set(sys.argv[2])
    root.mainloop()


if __name__ == '__main__':
    main()
