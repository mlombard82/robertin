# Welcome Pack (WP)

Sistema de **onboarding + redeem + entrega diferida** del Welcome Pack que conecta
**SCUM ↔ Discord** mediante un token único de un solo uso.

El jugador entra al servidor de SCUM, se conecta al Discord, pulsa el botón "Welcome Pack",
recibe por DM un token con formato `welcomepackXXXXXXXX`, lo escribe en el chat global
de SCUM y, **5 minutos después**, recibe la recompensa dentro del juego.

---

## Tabla de contenidos

1. [Flujo funcional](#flujo-funcional)
2. [Arquitectura](#arquitectura)
3. [Decisiones técnicas](#decisiones-técnicas)
4. [Esquema de base de datos](#esquema-de-base-de-datos)
5. [Estructura del proyecto](#estructura-del-proyecto)
6. [Variables de entorno](#variables-de-entorno)
7. [Puesta en marcha](#puesta-en-marcha)
8. [Pruebas](#pruebas)
9. [Operación y runbook](#operación-y-runbook)
10. [Verificación end-to-end](#verificación-end-to-end)
11. [Supuestos abiertos](#supuestos-abiertos)
12. [Fuera de alcance](#fuera-de-alcance)

---

## Flujo funcional

1. El jugador entra al servidor SCUM. El servidor (no este sistema) muestra en el
   chat el aviso configurado en el `.ini`: *"Conéctate a nuestro Discord..."*.
2. `log_parser` detecta la línea de login en los logs de SCUM y persiste al
   jugador `(steam_id, server_id)` en `wp_players`.
3. El jugador entra al Discord, pulsa el botón **Welcome Pack** del canal WP.
4. `discord_bot` genera (o reutiliza, si ya existe uno sin usar) un token
   `welcomepackXXXXXXXX`, lo guarda en `wp_tokens` con `status='unused'` y
   lo envía por DM al usuario.
5. El jugador escribe el token en el chat global de SCUM.
6. `log_parser` detecta la línea de chat, valida que coincide con el formato
   y guarda el evento en `wp_events` con `status='pending'`.
7. `processor` reclama el evento de forma segura, hace **consumo atómico** del
   token (`UPDATE ... WHERE status='unused'`), vincula `discord_user_id ↔ steam_id`,
   crea una entrada en `wp_deliveries` programada para *ahora + 5 minutos*, y
   envía por RCON el aviso *"Tu Welcome Pack será entregado en 5 minutos..."*.
8. `delivery_worker` ve el registro vencido, ejecuta el comando RCON de
   recompensa para el `steam_id`, marca la entrega como `entregado`, y envía
   por RCON el mensaje final *"Tu Welcome Pack ha sido entregado correctamente."*.

---

## Arquitectura

Cuatro procesos independientes que comparten **una sola base de datos PostgreSQL**.
No hay colas en memoria, ni Redis, ni broker: toda la coordinación es DB-driven,
los eventos sobreviven a reinicios y los workers pueden ejecutarse en N réplicas
de forma segura.

```
┌──────────────────┐   ┌──────────────────┐   ┌──────────────────┐
│  discord_bot     │   │  log_parser      │   │  processor       │
│  - botón WP      │   │  - tail logs     │   │  - reclama event │
│  - emite token   │   │  - login lines   │   │  - valida token  │
│  - DM al jugador │   │  - chat WP lines │   │  - bind ids      │
└────────┬─────────┘   └────────┬─────────┘   └────────┬─────────┘
         │ INSERT wp_tokens     │ INSERT wp_players    │ UPDATE wp_tokens
         │                      │ INSERT wp_events     │ INSERT wp_deliveries
         ▼                      ▼                      ▼
                      ┌────────────────────┐
                      │    PostgreSQL      │
                      └──────────┬─────────┘
                                 ▲
                                 │ reclama wp_deliveries vencidas
                                 │
                      ┌──────────┴─────────┐
                      │  delivery_worker   │
                      │  - recompensa RCON │
                      │  - confirmación    │
                      └────────────────────┘
```

Cada proceso es **independientemente reiniciable**. Si un worker se cae a mitad de
trabajo, el `locked_at` expira y otro lo recupera automáticamente.

---

## Decisiones técnicas

### Lenguaje y stack
- **Python 3.10+** con `asyncio` (todo el código está escrito async-first).
- **PostgreSQL 14+**: necesario por `FOR UPDATE SKIP LOCKED` nativo.
- **`discord.py` 2.x** para el bot.
- **`asyncpg`** como driver Postgres (sin ORM): consultas SQL crudas que reflejan
  literalmente los patrones de la especificación; el código se entiende leyendo el SQL.
- **`pydantic-settings`** para configuración por variables de entorno / `.env`.
- **`alembic`** para migraciones.

### Seguridad de concurrencia (la decisión más importante)
Cualquier número de instancias del `processor` y del `delivery_worker` puede correr
simultáneamente sin procesar el mismo registro dos veces. Esto se logra con tres
mecanismos combinados:

1. **`SELECT ... FOR UPDATE SKIP LOCKED`** al reclamar la fila: si otro worker la
   tiene, este la salta en vez de bloquearse.
2. **Lease con `locked_at`**: la fila se marca como `processing`/`entregando` con
   timestamp. Si un worker muere antes de finalizar, otro la recupera tras 5
   minutos (configurable con `WORKER_LEASE_MINUTES`).
3. **Consumo atómico del token**:
   ```sql
   UPDATE wp_tokens SET status='used', ...
   WHERE token = $1 AND status = 'unused'
   ```
   Si dos eventos compiten por el mismo token, solo uno actualiza la fila;
   el otro recibe `rows_affected = 0` → marcado como `duplicate`. **El token es
   verdaderamente de un solo uso, garantizado por la base de datos**, no por
   código de aplicación.

### Idempotencia
- Reproducir el mismo token N veces produce **una** entrega. Las repeticiones
  caen en `wp_events.status = 'duplicate'`.
- Reintentar un evento ya completado no produce efectos: el `UPDATE` atómico
  contra `status='unused'` es la barrera.
- El bot reutiliza un token `unused` existente del usuario antes de crear uno
  nuevo, así no se acumulan tokens huérfanos.

### Persistencia del cursor de logs
`log_parser` guarda en la tabla `wp_log_cursor` el byte-offset por archivo,
de modo que un reinicio reanuda exactamente donde se quedó: ni se pierden
líneas ni se reprocesan.

### Cliente RCON propio
Implementación mínima del protocolo Source-RCON (`src/wp/scum/rcon.py`),
con autenticación, reconexión automática y serialización por `asyncio.Lock`.
Se eligió escribirlo en lugar de tomar una dependencia externa porque:
- el protocolo es trivial (3 tipos de paquetes),
- las librerías existentes son síncronas o están abandonadas,
- nos permite control total sobre timeouts y reconexión.

### Notificaciones in-game como best-effort
Los mensajes RCON ("5 minutos" y "entregado correctamente") son enviados después
de que la transacción de DB se haya hecho commit. Si el RCON falla, **no se hace
rollback de la entrega**: el efecto importante (binding o entrega) ya quedó
persistido. El error se registra para observabilidad.

### Configuración del comando de recompensa
El comando RCON que entrega el pack se define en `WP_REWARD_COMMAND_TEMPLATE`
(con sustitución `{steam_id}`). Cambiar la recompensa **no requiere tocar
código**, solo editar el `.env`.

---

## Esquema de base de datos

Definido en `migrations/versions/0001_initial.py`. Resumen:

| Tabla            | Propósito |
|------------------|-----------|
| `wp_players`     | Jugadores observados en el servidor; se rellena `discord_user_id` al hacer binding. |
| `wp_tokens`      | Token emitido por el bot. PK: `token`. Estados: `unused`, `used`. |
| `wp_events`      | Cada token escrito en el chat. Estados: `pending`, `processing`, `done`, `duplicate`, `failed`. |
| `wp_deliveries`  | Entrega programada del WP. Estados: `programado`, `entregando`, `entregado`, `failed`. |
| `wp_log_cursor`  | Offsets de bytes por archivo de log para reanudar tras reinicio. |
| `wp_meta`        | Clave/valor (p.ej. `wp_button_message_id` para idempotencia del botón). |

Los `CHECK` y los **índices parciales** (sólo sobre filas activas) hacen que la
selección de trabajo del worker sea barata aunque haya millones de filas
históricas.

---

## Estructura del proyecto

```
robert/
├── pyproject.toml
├── Dockerfile
├── docker-compose.yml
├── alembic.ini
├── Makefile
├── .env.example
├── migrations/
│   ├── env.py
│   ├── script.py.mako
│   └── versions/
│       └── 0001_initial.py
├── src/wp/
│   ├── config.py             # pydantic-settings
│   ├── db.py                 # pool asyncpg + helpers de transacción
│   ├── models.py             # dataclasses para filas y líneas de log
│   ├── tokens.py             # generador y validador de tokens
│   ├── scum/
│   │   ├── rcon.py           # cliente RCON async (Source protocol)
│   │   ├── log_tail.py       # tail de archivos con rotación + offsets en DB
│   │   └── parser.py         # regex para chat y login lines
│   ├── discord_bot.py        # bot + View persistente con botón WP
│   ├── log_parser.py         # worker: tail logs → wp_players / wp_events
│   ├── processor.py          # worker: claim wp_events → bind → delivery
│   ├── delivery_worker.py    # worker: claim due wp_deliveries → RCON
│   └── cli.py                # `python -m wp.cli {bot|parser|processor|delivery}`
└── tests/
    ├── conftest.py           # arranca Postgres efímero con testcontainers
    ├── test_tokens.py        # unit
    ├── test_parser.py        # unit
    ├── test_processor.py     # integración (requiere Docker)
    └── test_delivery.py      # integración (requiere Docker)
```

---

## Variables de entorno

Copiar `.env.example` a `.env` y rellenar. Variables relevantes:

| Variable                          | Descripción |
|-----------------------------------|-------------|
| `DB_DSN`                          | DSN PostgreSQL, ej. `postgresql://wp:wp@localhost:5432/wp` |
| `DISCORD_TOKEN`                   | Bot token de Discord. |
| `WP_GUILD_ID`                     | ID del servidor de Discord. |
| `WP_CHANNEL_ID`                   | ID del canal donde se publica el botón WP. |
| `WP_SERVER_NAME`                  | Nombre que se muestra en el DM (`Bienvenido a #...`). |
| `RCON_HOST`, `RCON_PORT`, `RCON_PASSWORD` | Conexión RCON al servidor SCUM. |
| `WP_REWARD_COMMAND_TEMPLATE`      | Comando que se ejecuta al entregar. `{steam_id}` se sustituye en runtime. |
| `SCUM_LOG_DIR`                    | Ruta donde el servidor SCUM escribe sus logs (`chat_*`, `login_*`). |
| `SCUM_LOG_POLL_INTERVAL`          | Segundos entre cada barrido de archivos cuando no hay datos nuevos. |
| `SCUM_SERVER_ID`                  | Identificador del servidor (se persiste en `wp_players` / `wp_events`). |
| `WORKER_IDLE_SLEEP_MIN/MAX`       | Sleep aleatorio del worker cuando no hay trabajo (segundos). |
| `WORKER_LEASE_MINUTES`            | Antes de cuántos minutos un evento `processing`/`entregando` se considera huérfano. |
| `WP_DELIVERY_DELAY_MINUTES`       | Minutos entre el binding y la entrega (5 según la spec). |

---

## Puesta en marcha

### Opción A — Todo en Docker (recomendada)

Necesitas tener **Docker Desktop** instalado y corriendo.

```bash
cp .env.example .env
# Edita .env con tu DISCORD_TOKEN, RCON_*, etc.

docker compose up --build
```

El primer `up` levanta:
- `postgres` (con healthcheck),
- `bot`, `parser`, `processor`, `delivery` (esperan a Postgres saludable).

Las migraciones aún se aplican manualmente la primera vez (ver más abajo). Para
incluirlas en el arranque, agregar un servicio `migrate` al compose o ejecutar
`alembic upgrade head` antes del primer arranque.

### Opción B — Local, fuera de Docker

Requisitos: Python 3.10+, PostgreSQL accesible.

```bash
# 1. Instalar dependencias
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# 2. Levantar Postgres (puede ser en Docker)
docker compose up -d postgres

# 3. Aplicar migraciones
DB_DSN=postgresql://wp:wp@localhost:5432/wp alembic upgrade head

# 4. En cuatro terminales distintas:
make bot         # discord bot
make parser      # tail de logs
make processor   # consume wp_events
make delivery    # entrega WP vencidos
```

El comando equivalente directo es `python -m wp.cli {bot|parser|processor|delivery}`.

### Configuración del bot de Discord

1. Crear una aplicación en https://discord.com/developers/applications.
2. Añadir un **Bot** y copiar el token a `DISCORD_TOKEN`.
3. Invitar el bot al servidor con permisos: `Send Messages`, `Embed Links`,
   `Read Message History` en el canal WP.
4. Copiar el ID del servidor (`WP_GUILD_ID`) y del canal (`WP_CHANNEL_ID`).
5. Al primer arranque del bot, este publica el mensaje con el botón WP en el
   canal y guarda su `message_id` en `wp_meta`. Si se borra el mensaje, en el
   siguiente arranque se vuelve a publicar.

---

## Pruebas

Test suite completa (21 tests):

```bash
make test
# o, equivalente:
PYTHONPATH=src pytest -q
```

- **12 unit tests** (`test_tokens.py`, `test_parser.py`) — corren sin
  dependencias externas.
- **9 integración** (`test_processor.py`, `test_delivery.py`) — levantan
  un Postgres efímero vía `testcontainers`. **Requieren Docker corriendo**.
  Si Docker no está disponible, se saltan automáticamente.

Cobertura de los tests de integración:
- happy path completo (token válido → binding → delivery programada),
- token desconocido → `wp_events.status='failed'`,
- token duplicado → segundo evento marcado `duplicate`, sin segunda entrega,
- recuperación de lease tras worker caído (registro stale en `processing`),
- 8 workers concurrentes vs 30 eventos: cada uno procesado **exactamente una vez**,
- entrega futura no se reclama; entrega vencida se reclama y se marca `entregado` solo una vez bajo concurrencia.

---

## Operación y runbook

### Escalar workers
`processor` y `delivery_worker` son sin estado. Para más throughput:
- En Docker: `docker compose up --scale processor=3 --scale delivery=2`.
- Manual: lanzar más instancias del comando `python -m wp.cli processor`.

El `bot` y el `parser` están pensados como singleton (un bot por canal, un
tailer por directorio de logs) — no replicarlos.

### Inspección rápida
```sql
-- ¿Cuántos tokens activos sin redimir?
SELECT count(*) FROM wp_tokens WHERE status='unused';

-- ¿Hay eventos atascados?
SELECT id, status, locked_at, error
FROM wp_events
WHERE status IN ('processing','failed')
ORDER BY created_at DESC LIMIT 50;

-- ¿Entregas pendientes en los próximos 10 minutos?
SELECT id, steam_id, entregar_en
FROM wp_deliveries
WHERE status='programado' AND entregar_en BETWEEN NOW() AND NOW() + INTERVAL '10 minutes'
ORDER BY entregar_en;
```

### Recuperación manual
Si por algún motivo una entrega quedó en `entregando` con error y se quiere
forzar reintento inmediato:
```sql
UPDATE wp_deliveries
SET status='programado', locked_at=NULL, error=NULL
WHERE id = $1;
```
El siguiente sweep del `delivery_worker` la tomará.

### Logs
Cada proceso emite logs estructurados a stdout. Captúralos con `journalctl`,
`docker logs`, o el agregador que prefieras.

---

## Verificación end-to-end

Manual, contra un servidor SCUM de pruebas y un guild de Discord de pruebas:

1. `docker compose up -d postgres && alembic upgrade head`
2. Llenar `.env` con bot token, RCON, log dir.
3. `docker compose up bot parser processor delivery`
4. En Discord: entrar al guild, pulsar el botón **Welcome Pack** → recibir DM
   con un token `welcomepackXXXXXXXX`.
5. En SCUM: entrar al servidor, escribir el token en chat global.
6. En ~2 segundos: el chat in-game muestra el aviso de "5 minutos";
   `SELECT * FROM wp_deliveries` muestra `status='programado'` con `entregar_en`
   5 min en el futuro; `wp_tokens.status='used'`.
7. Esperar 5 min: el chat in-game muestra "entregado correctamente"; la
   recompensa aparece en inventario; `wp_deliveries.status='entregado'`.
8. Reescribir el mismo token en chat → no hay segunda entrega; aparece un
   `wp_events` con `status='duplicate'`.
9. Matar el `processor` durante un evento `processing` → confirmar que otra
   instancia (o el reinicio del mismo) lo recupera tras `WORKER_LEASE_MINUTES`.

---

## Supuestos abiertos

- **Comando de recompensa.** SCUM no expone una API estándar para entregar
  ítems a un `steam_id` arbitrario sin que el admin esté in-game. La
  implementación asume que existe un comando o mod tipo `#GiveWelcomePack <steam_id>`
  configurado vía `WP_REWARD_COMMAND_TEMPLATE`. Si tu setup usa otro mecanismo
  (por ejemplo un mod que requiere varios comandos en secuencia, o un endpoint
  HTTP de un panel externo), reemplaza únicamente el método
  `ScumRcon.deliver_pack` en `src/wp/scum/rcon.py` — el resto del sistema no
  cambia.
- **Formato de los logs de SCUM.** Los regex en `src/wp/scum/parser.py` cubren
  el formato canónico de chat (`'STEAMID:Name(N)' 'Global: msg'`) y de login
  (`'STEAMID:Name(N)' logged in at: ...`). Si tu versión del servidor emite un
  formato distinto, ajusta esos dos regex; los tests `tests/test_parser.py`
  documentan el formato esperado.
- **Verificación de DMs.** Si el usuario tiene los DMs cerrados, el bot
  responde de forma efímera "no pude enviarte un DM". No hay fallback a un
  mensaje en canal por privacidad del token.

---

## Fuera de alcance

Decisiones explícitas que **no** forman parte de esta implementación:

- El mensaje *"Conéctate a nuestro Discord..."* in-game: la spec indica que
  está configurado en el `.ini` del servidor, no en código.
- Reenviar el resto del chat (no-WP) a un sistema de chat externo: hay un punto
  de extensión claro en `log_parser.run()` para añadirlo.
- Dashboard / panel admin / métricas: los logs son JSON-friendly y se pueden
  consumir desde cualquier agregador; un panel se construye encima sin tocar
  el core.
