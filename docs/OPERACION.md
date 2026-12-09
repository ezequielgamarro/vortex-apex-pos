# Operación del POS (guía del proveedor)

Todo lo que sigue usa **tu llave privada** (`tools_licencia/vortex_private.key`).
Esa llave vive solo en tu PC, con backup en un lugar seguro. Si la perdés no podés
firmar más códigos; si se filtra, cualquiera puede.

## 1. Dar de alta un cliente nuevo

El programa **no trae ninguna cuenta ni contraseña por defecto**. La primera vez
que abre, muestra "Configuración inicial" con la **huella** de esa PC.

1. Instalá el programa. Al abrirlo ves la huella (`POS-XXXXXXXXXXXXXXXX-DEMO`).
   - Presencial: la leés vos. Remoto: el cliente te la manda por WhatsApp.
2. Ejecutá `tools_licencia\Generar_Alta.bat`. Pegás la huella, elegís el **rubro** y,
   si es una instalación **remota**, un **Cliente ID** (ej. `libreria-pedro`).
3. Te da un código `VXA...`. El cliente lo pega en la pantalla y elige su nombre,
   correo y contraseña. Ese usuario es el **administrador del comercio**.
4. Desde "Usuarios", el administrador crea cajeros u otros administradores.

> Con **Cliente ID** la huella **cambia** (depende de él). Después del alta pedile
> la huella nueva (menú de licencia) y emití la licencia con esa.
> En presencial podés usar `configurar_cliente.py` en vez del Cliente ID del código.

El código de alta solo sirve para esa PC y solo mientras no exista ningún usuario.

## 2. Licencia: mensual o perpetua (pago único)

1. El cliente te manda su huella (pantalla de licencia).
2. `tools_licencia\Generar_Licencia.bat`: pegás la huella y elegís el **tipo**:
   - **1 = mensual** (como antes): pedís vencimiento y días de gracia. El
     formato por defecto es **VX2** (lleva número de serie).
   - **2 = perpetua** (pago único, `VXP`): sin vencimiento. No se pide fecha
     ni gracia; el código ya no vence nunca para esa máquina.
3. El cliente pega el código en la pantalla de licencia (solo administrador).

- **VX2/VXP** no se pueden repetir: un código más viejo que el último aplicado
  se rechaza.
- **VX1** (formato original, siempre mensual) sigue funcionando; elegilo solo
  si el cliente tiene una versión del POS **anterior** a esta actualización
  (esas no entienden VX2 ni VXP).
- Si falla la comprobación de licencia por un error del programa, **se deja vender**
  (decisión de negocio). Vencida la licencia, se bloquean las escrituras
  (ventas, caja, catálogo) pero se puede consultar y exportar todo.
- El vencimiento (o la ausencia de vencimiento, en una perpetua) sale de la
  **firma** del código guardado: editar la base de datos no lo extiende ni lo
  inventa. Si la columna de vencimiento queda en blanco sin un código VXP
  verificado detrás, el programa lo trata como licencia faltante y bloquea
  (no como "activa para siempre").
- La demo de 30 días cuenta desde la primera instalación (archivo `instalacion.json`
  en la carpeta de datos). Borrar la base no la reinicia.
- **Cambio de PC (reemisión):** es manual, igual que antes. El cliente te
  manda la huella nueva y generás otro código (mensual o perpetuo según lo
  que haya pagado) con `Generar_Licencia.bat`. El script anota cada emisión
  en `tools_licencia\registro_emisiones.csv` (solo en tu PC, no se sube al
  repo) para que puedas ver cuántas veces reemitiste por cliente. No hay
  límite automático de reemisiones.

## 3. El cliente olvidó la contraseña

1. En el login, "¿Olvidaste tu contraseña?" muestra la huella de la PC.
2. Te la manda con su correo. Ejecutá `tools_licencia\Generar_Recuperacion.bat`.
3. Le mandás el código `VXR...` (vale 3 días, una sola vez, solo para esa PC).
4. Lo pega con una contraseña nueva. Solo sirve para cuentas de **administrador**.

Antes de enviarlo, confirmá por otro medio que quien lo pide es el dueño.

## 4. Permisos

- **Cajero**: cobra, abre/cierra **su propia caja**, ve solo **sus ventas**; no ve costos ni márgenes ni puede exportar el catálogo.
- **Administrador**: todo, incluidas las cajas y ventas de todos.

## 5. Respaldos

Al abrir el programa (máx. una vez cada ~20 h) se copia la base a
`<carpeta de datos>\backups\` (se guardan las últimas 7). **Está en la misma PC**:
pedile al cliente que copie esa carpeta a un pendrive o a la nube cada tanto.
La carpeta de datos está dentro de `%APPDATA%` y lleva el nombre de la app (a verificar
en la primera instalación real: `Punto de Venta` o `pos-escritorio`); ahí también están
`pos_local.db`, `secret.key` e `instalacion.json`.

## 6. Lector de códigos de barras

Funciona con cualquier lector USB o Bluetooth en **modo teclado** (el que viene de fábrica) que termine la lectura con **Enter** (sufijo por defecto en casi todos) o con **Tab**. No hace falta instalar nada.

- **POS:** leer un código agrega el producto al carrito, aunque el cursor no esté en el buscador. Si el código no existe, el administrador ve un acceso para crear el producto con ese código; el cajero solo ve el aviso.
- **Inventario:** leer un código abre la edición del producto, o el alta con el código ya cargado si no existe. En el alta, el cursor arranca en el campo de código y el Enter del lector no envía el formulario. Si el código ya pertenece a otro producto, aparece un aviso.
- Si el lector no agrega ningún sufijo, configuralo con el código de programación del fabricante ("sufijo Enter" / "CR").
- **Prueba con el lector real (3 pasos):** (1) en el POS, con el cursor fuera del buscador, leé un producto cargado: debe sumarse al carrito; (2) leé un código inexistente: debe avisar y, si sos administrador, ofrecer crearlo; (3) en Inventario leé el mismo código: debe abrir la edición. Si algo falla, anotá la marca y el modelo del lector.

## 7. Desarrollo

```
python -m venv app/.venv
app/.venv/Scripts/pip install -r app/requirements-dev.txt
app/.venv/Scripts/python -m pytest tests -q          # pruebas (no tocan tu base)
npm run build:css                                      # estilos (prerequisito del backend)
npm run build:cython                                   # opcional: compila la licencia (ver sección 9)
npm run build:backend                                  # construye dist/pos-backend.exe
npm install ; npm run dist                             # genera el instalador (build:full ya incluye css+cython+backend)
```

- `ENV=development` en un `.env` habilita `/docs`. Sin `.env` el programa arranca en modo seguro.
- `ADMIN_PASSWORD` en un `.env` crea un administrador en una base **vacía** (solo para desarrollo).
- El `secret.key` de cada instalación se genera solo; no se versiona.
- No agregues `<script>` ni `onclick=` en línea al frontend: la CSP los bloquea (hay una prueba que lo vigila).

## 8. Firmar el instalador

Sin firma, Windows SmartScreen muestra "Windows protegió tu PC" al instalar. Para evitarlo
hace falta un **certificado de firma de código** (se compra, no se puede generar):

- **EV (recomendado):** el aviso desaparece desde la primera instalación. Viene en un token USB.
- **OV (estándar):** más barato; el aviso baja a medida que el instalador gana reputación.

Con el certificado en un archivo `.pfx`:

```
set CSC_LINK=C:\ruta\certificado.pfx
set CSC_KEY_PASSWORD=la-clave-del-certificado
npm run dist:firmado
```

`dist:firmado` se detiene si falta alguna de las dos variables (no genera un instalador sin
firmar sin avisar). `npm run dist` sigue generando el instalador sin firmar. La clave del
certificado va solo en variables de entorno: no la guardes en el repositorio.

## 9. Límites conocidos

- La licencia local es una **barrera comercial**, no una defensa criptográfica: la
  huella usa datos del equipo (MachineGuid de Windows, serie del volumen, BIOS) que un
  usuario con conocimientos puede falsificar, y quien borre la base **y** `instalacion.json`
  reinicia la demo. La huella cambia si se reinstala Windows, se cambia el disco o la placa:
  hay que emitir la licencia otra vez.
- El instalador **no está firmado** hasta que compres un certificado (ver sección 8).
- El backend compila con `pos-backend.exe` de PyInstaller. Los módulos con la lógica
  de licencia (`app/services/licencia_firma.py` y `licencia_service.py`) se pueden
  compilar a extensión nativa con Cython antes de empaquetar (`npm run build:cython`,
  parte de `npm run build:full`; ver `tools_build/compilar_licencia_cython.py`). Con
  eso, esos dos módulos NO quedan como bytecode Python legible con un descompilador
  común. Requiere un compilador de C instalado (en Windows: "Build Tools for Visual
  Studio", workload "Desktop development with C++"); si no está, el paso se omite
  solo y el build sigue en Python puro, sin romperse. El resto del backend (routers,
  modelos, frontend) sigue sin compilar: compilar FastAPI con Cython es frágil y el
  beneficio de hacerlo ahí es menor, así que quedó fuera a propósito.
- La licencia perpetua (VXP) resuelve el salto a venta única, pero **no impide por
  sí sola** que alguien copie el instalador o la carpeta instalada a otra PC: ahí
  la huella no coincide y la licencia queda inválida para esa máquina nueva. El
  riesgo real no es "copiar y listo", sino que alguien con conocimientos técnicos
  parchee el `.exe` o reemplace `app/licencia_public.key` por una propia. No hay
  verificación de integridad del `.exe` en tiempo de ejecución (quedó fuera de
  alcance por decisión del proveedor, nivel de protección "básico").
