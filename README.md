# Genrer

Streamlit app para analizar playlists de referencia, proponer géneros a partir de texto, revisar canciones y crear una nueva playlist en Spotify.

## Configuración

Crea una app en Spotify for Developers y configura su Redirect URI con la URL de tu instancia Streamlit, por ejemplo `https://tu-app.streamlit.app`. La URI debe coincidir exactamente con `SPOTIPY_REDIRECT_URI`.

En local, configura un `.env`; en Streamlit Community Cloud, añade estas claves en App settings → Secrets:

```toml
SPOTIPY_CLIENT_ID = "..."
SPOTIPY_CLIENT_SECRET = "..."
SPOTIPY_REDIRECT_URI = "https://tu-app.streamlit.app"
```

En modo de desarrollo, añade las cuentas de prueba a la lista de usuarios permitidos de Spotify.

```bash
pip install -r requirements.txt
streamlit run main.py
```

## Flujo

Conecta Spotify, introduce una o varias playlists, revisa las fuentes, estadísticas y clasificación editable, elige géneros y comprueba la vista previa antes de crear la playlist pública o privada.

Spotify ha retirado o restringido endpoints de audio y ha marcado los géneros de artista como obsoletos. La clasificación de Genrer es una sugerencia heurística basada en texto y no pretende ser una taxonomía oficial.
