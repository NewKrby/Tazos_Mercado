# Mercado de tazos

Mercado de tazos hecho con **FastAPI (Python)**. Cada compra y reventa se registra en una cadena de bloques propia (SHA-256 + prueba de trabajo, varias transacciones por bloque, árbol de Merkle y firmas digitales Ed25519) que se guarda en un solo archivo JSON.

- **Comprador**: ve los tazos a la venta (del mercado o de reventa), compra, revende los suyos y consulta el historial de cada tazo con su dueño anterior.
- **Administrador**: ve quién compra, quién revende, ganancias por reventa, volumen y tazos que más cambian de dueño; crea y retira tazos; prueba qué pasa si alguien modifica un bloque.
- **Visitante** (sin cuenta): puede ver el mercado, los historiales y la cadena, pero no comprar.

## Cómo correrlo (menos de 5 minutos)

Necesitas Python 3.10 o más nuevo.

```bash
cd tazos_market
python -m venv .venv
source .venv/bin/activate        # En Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m uvicorn app.main:app --reload
```

Abre <http://127.0.0.1:8000/>. La primera vez se crea `data/db.json` con datos de ejemplo (tarda unos segundos porque mina los bloques). Para empezar de cero, borra ese archivo y reinicia.

La documentación automática de la API está en <http://127.0.0.1:8000/docs>.

## Novedades de la versión 2

- **Recorrido guiado (driver.js)**: botón "Ayuda" en cada pantalla; arranca solo la primera vez de cada rol.
- **Seguridad de acceso**: sesiones JWT que expiran (30 min, se renuevan con la actividad y se cancelan al salir), bloqueo de 5 min tras 5 intentos fallidos, verificación en dos pasos (TOTP con QR y 8 códigos de respaldo) y registro de auditoría encadenado con hash.
- **Cadena**: cada transacción va firmada (Ed25519), las transacciones esperan en una cola y se agrupan en bloques de 3 (o el administrador las mina ya), y cada bloque guarda su raíz de Merkle con "Prueba de Merkle" verificable en la interfaz.
- **Administrador**: debe activar 2FA en su primer ingreso (página Seguridad) antes de usar el panel. Para desactivar esa exigencia en pruebas: `TAZOS_ADMIN_2FA=0`.
- Variables opcionales: `TAZOS_SECRET` (secreto del servidor), `TAZOS_ACCESS_TTL` (segundos de vida del token).
- Si existe un `db.json` de la versión 1, se respalda como `data/db.v1.respaldo.json` y se crea uno nuevo.
- **Limitación honesta**: las llaves privadas de los usuarios las guarda el servidor cifradas (`data/keys.json`, `data/secret.key`; no se suben a git). Es firma custodiada, no en el dispositivo del usuario.

## Cuentas de ejemplo

| Usuario | Contraseña | Rol |
|---|---|---|
| `admin` | `admin123` | Administrador |
| `ana`, `luis`, `marta`, `pablo` | `demo123` | Comprador (saldo inicial $500, virtual) |

También puedes crear una cuenta de comprador desde "Entrar" → "Crear una cuenta nueva".

## Qué ver para la demostración

1. Entra como `pablo` y compra el tazo **TZ-010**. Abre su historial: verás el bloque de creación y el de compra.
2. Entra como `ana` y mira el tazo **TZ-009** en "Mi colección": ponlo a la venta y vuelve a entrar con otro usuario para comprarlo. El historial mostrará a Ana como dueño anterior.
3. Entra como `admin` → "Compradores y revendedores": verás quién compra, quién revende y cuánto ganó cada quien.
4. Como `admin` → "Pruebas de integridad": altera un bloque. La app **no se detiene**, pero cancela cualquier compra (error 409) porque los datos ya no coinciden con el bloque al que se había llegado. "Deshacer alteración" lo repara.
5. También puedes abrir `data/db.json`, cambiar a mano el dueño de un tazo y probar a comprar: se detecta igual.

## Laboratorio de minado

En "Cadena de bloques" hay un laboratorio para ver cómo funciona el minado: eliges la dificultad (1 a 6 ceros), escribes un texto y pulsas **Minar bloque**. Muestra el tiempo que tardó, los intentos (nonce), la velocidad, el hash encontrado con sus ceros resaltados y el bloque completo en JSON. Cada prueba queda en una tabla para comparar dificultades.

También puedes elegir en **Bloque a minar** uno de los bloques que ya existen para volver a minarlo (con otra dificultad o con otro texto) y compararlo con el original. Eso en una cadena real estaría mal, porque cambia el hash y rompe los bloques siguientes; aquí es solo para practicar. Todo es de práctica: **no se guarda en la cadena** ni en `data/db.json`. Si tarda más de 60 segundos se detiene.

## Imágenes de los tazos

Cada tazo se muestra como una ficha que **gira sobre su eje vertical** al pasar el mouse (y siempre en su historial). La cara frontal es su imagen y el reverso muestra el número del tazo.

Hay dos formas de cambiar la imagen:

1. **Desde la app:** entra como `admin` → "Inventario" → botón **Imagen** de cada tazo (o al crear un tazo nuevo).
2. **Copiando el archivo a mano:** pon la imagen en `data/images/` con el código del tazo como nombre, por ejemplo `data/images/TZ-001.png` (también `.jpg`, `.webp` o `.gif`). Recarga la página.

Las imágenes no forman parte de la cadena de bloques, así que cambiarlas no rompe nada. Si un tazo no tiene imagen, se muestra un disco de color según su rareza.

## Cómo está organizado

```
app/blockchain.py   hash, minado, validación de la cadena y reconstrucción de dueños
app/crypto.py       llaves Ed25519, firmas y bóveda cifrada
app/auth.py         JWT, bloqueo por intentos y TOTP
app/audit.py        registro de auditoría encadenado
app/store.py        lectura/escritura atómica del JSON (si algo falla, no se guarda nada)
app/services.py     reglas del mercado: compra, reventa, historial, analíticas, demo
app/main.py         rutas de la API y permisos por rol
app/seed.py         datos de ejemplo
data/images/        imágenes de los tazos (TZ-001.png, etc.)
static/             interfaz web (HTML, CSS y JavaScript sin dependencias)
tests/              pruebas con pytest
```

Ejecutar las pruebas: `python -m pytest -q` (44 pruebas).

## Reglas importantes

- Una venta es un bloque `[TRANSFER]` con el vendedor, el comprador y el precio. El dueño anterior de un tazo sale de ese historial.
- Antes de cada operación se valida toda la cadena y que el JSON coincida con ella. Si no coincide, se cancela con el mensaje del bloque que falló.
- Solo un comprador puede quedarse con un tazo: las compras se procesan una a una con un candado.
- El dinero es virtual y las contraseñas se guardan con hash y sal; es un proyecto académico, no está pensado para producción (no hay HTTPS).
- La dificultad del minado (4 ceros por defecto) se cambia en el parámetro `difficulty` de `seed()` en `app/seed.py`.
