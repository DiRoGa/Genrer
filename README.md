# Genrer

Divide una playlist grande de Spotify en subplaylists por género.

1. Entra con Spotify y elige una de tus playlists, o pega un enlace.
2. Genrer asigna un género a cada artista. «Buscar géneros» consulta MusicBrainz para los que falten.
3. Corrige lo que quieras en la pestaña «Canciones».
4. Crea una playlist por cada género, o una sola mezcla con los que elijas.

La playlist original no se modifica.

## Instalación

Necesitas Python 3.11 o posterior y una cuenta de Spotify Premium. Cada persona usa su propia app de Spotify.

1. En el [panel de Spotify for Developers](https://developer.spotify.com/dashboard) crea una app con la **Web API** y esta Redirect URI, tal cual:

   ```
   http://127.0.0.1:8501
   ```

   Spotify no admite `localhost`.
2. Descarga el proyecto e instala las dependencias:

   ```bash
   git clone https://github.com/DiRoGa/Genrer.git
   cd Genrer
   python -m venv venv
   venv\Scripts\activate        # en macOS o Linux: source venv/bin/activate
   pip install -r requirements.txt
   ```
3. Copia `.env.example` como `.env` y pon el Client ID y el Client Secret de tu app.
4. Arráncala y abre <http://127.0.0.1:8501>:

   ```bash
   streamlit run main.py
   ```

Las apps nuevas empiezan en el nivel Personal de Spotify: uso no comercial, para ti y hasta cinco personas más, que debes añadir en **User Management**.

En Streamlit Community Cloud, pon las mismas claves en *App settings → Secrets* y usa la URL de tu app como Redirect URI.

## Cómo está hecho

| Archivo | Qué hace |
|---|---|
| `main.py` | Interfaz (Streamlit) |
| `genre_service.py` | Familias de géneros y clasificación de etiquetas |
| `genre_pipeline.py` | Motor: consulta las fuentes por artista y reparte las canciones. No depende de Spotify |
| `musicbrainz_service.py` | Géneros de MusicBrainz, consultados por lotes |
| `sources_service.py` | Peticiones, caché y fuentes opcionales |
| `spotify_service.py` | Lectura y creación de playlists, y géneros de Spotify |

Para cambiar los géneros, edita `FAMILIES` en `genre_service.py`. La clasificación usa reglas, no modelos de IA.

Pruebas, sin conexión: `python -m unittest discover tests`

## Límites conocidos

- El género es del artista, no de cada canción.
- Las playlists creadas por Spotify no se pueden leer con su API. Copia sus canciones a una tuya.
- MusicBrainz rechaza peticiones cuando está saturado. Genrer reintenta y, si no basta, puedes repetir la búsqueda sin perder lo encontrado.

### Fuentes opcionales

Deezer e iTunes están desactivadas. Los [términos de Deezer](https://developers.deezer.com/termsofuse) exigen su aprobación y Apple limita su [API de búsqueda](https://performance-partners.apple.com/search-api) a promocionar su tienda. Si tu uso lo permite, actívalas en `.env` con `GENRER_EXTRA_SOURCES=deezer,itunes`.

## Datos y licencia

El código tiene licencia MIT. Las etiquetas de género de [MusicBrainz](https://musicbrainz.org) son [CC BY-NC-SA 3.0](https://creativecommons.org/licenses/by-nc-sa/3.0/), solo para uso no comercial. Consulta también la [política de privacidad](PRIVACY.md) y las [normas de Spotify](https://developer.spotify.com/policy).

Genrer no está afiliada a Spotify.
