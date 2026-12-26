# Copia selectiva

Herramienta portable para Windows: muestra el árbol de carpetas con casillas y tamaños,
excluye nubes de puntos, DEMs y ortofotos, y copia el resto (por ejemplo a un pendrive).
No requiere instalación ni Python.

## Descargar

- **[CopiaSelectiva.exe](https://github.com/maurelia/copia-selectiva/releases/latest/download/CopiaSelectiva.exe)** (programa)
- **[COPIA_ROBOCOPY.bat](https://github.com/maurelia/copia-selectiva/releases/latest/download/COPIA_ROBOCOPY.bat)** (respaldo con robocopy si el PC bloquea el .exe)
- **[CopiaSelectiva.zip](https://github.com/maurelia/copia-selectiva/releases/latest/download/CopiaSelectiva.zip)** (todo junto)

## Uso

1. En el PC de origen, descargar CopiaSelectiva.exe (enlace arriba) o traerlo en un pendrive,
   y abrirlo con doble clic. No se instala nada ni necesita Python.
   - Si Windows avisa "editor desconocido": Más información > Ejecutar de todas formas.
   - Si el PC bloquea el .exe: usar COPIA_ROBOCOPY.bat (usa robocopy, que viene con
     Windows). Pide origen y destino, muestra cuánto se copiará y luego copia.
     Lo excluido se cambia editando las líneas CARPETAS y EXTENSIONES del .bat.
2. Origen: la carpeta del proyecto. Destino: la carpeta en el disco externo.
   Se copia el CONTENIDO del origen dentro del destino.
3. "Analizar origen": muestra el árbol con tamaño total y lo que se copiará.
   - Las carpetas con nombre de nube / ortofoto / DEM / LiDAR se desmarcan solas (en naranjo).
     «LAS» solo cuenta si es el nombre de la carpeta (LAS, 01.LAS), no dentro de una frase.
   - Los tipos marcados arriba (.las .laz .e57 .tif .ecw ...) se excluyen en TODAS las carpetas.
   - Opcional: excluir archivos mayores a N MB, u otras extensiones.
4. Clic en el nombre de una carpeta = marcar/desmarcar con todo su contenido.
5. "Copiar". Se puede cancelar y retomar: lo que ya está copiado igual se omite.
   Nada se borra en el destino.

Pendrive:
- Si el pendrive es FAT32 no admite archivos de más de 4 GB: el programa lo detecta,
  avisa y los omite (quedan en el registro). exFAT o NTFS no tienen ese límite.
- Si no alcanza el espacio, desmarcar carpetas y copiar en varios viajes;
  "Guardar selección" ayuda a recordar qué se llevó en cada viaje.

Resultado en el destino:
- _COPIA_LOG_fecha.csv: cada archivo con su acción (COPIADO, OMITIDO_EXISTE,
  EXCLUIDO_CARPETA, EXCLUIDO_TIPO, EXCLUIDO_TAMANO, ERROR). Abre en Excel.
- _EXCLUIDO_DE_LA_COPIA.txt dentro de cada carpeta excluida: qué había y cuánto pesaba.
- "Guardar selección" deja un .json para repetir la misma copia otra vez.

Código fuente: copia_selectiva.py (recompilar: python -m PyInstaller --onefile --windowed --name CopiaSelectiva copia_selectiva.py)
