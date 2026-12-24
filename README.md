# Genrer

Split a big Spotify playlist into one playlist per genre.

1. Sign in with Spotify and choose one of your playlists, or paste a link.
2. Genrer gives each artist a genre, using Spotify and Wikidata. "Find missing genres" asks MusicBrainz about the rest.
3. Correct anything you like in the Songs tab.
4. Create one playlist per genre, or a single playlist with the genres you pick.

The Stats tab has charts and facts about your songs. Your original playlist isn't changed.

## Setup

You need Python 3.11 or later and a Spotify Premium account. Everyone uses their own Spotify app.

1. In the [Spotify for Developers dashboard](https://developer.spotify.com/dashboard), create an app with the **Web API** and exactly this redirect URI:

   ```
   http://127.0.0.1:8501
   ```

   Spotify doesn't accept `localhost`.
2. Download the project and install its dependencies:

   ```bash
   git clone https://github.com/DiRoGa/Genrer.git
   cd Genrer
   python -m venv venv
   venv\Scripts\activate        # on macOS or Linux: source venv/bin/activate
   pip install -r requirements.txt
   ```
3. Copy `.env.example` to `.env` and add your app's client ID and client secret.
4. Start it and open <http://127.0.0.1:8501>:

   ```bash
   streamlit run main.py
   ```

New apps start on Spotify's Personal tier: non-commercial use, for you and up to five other people, who you need to add under **User Management**.

On Streamlit Community Cloud, add the same keys under *App settings → Secrets* and use your app's URL as the redirect URI.

## How it's built

| File | What it does |
|---|---|
| `main.py` | Interface (Streamlit) |
| `motion.py` | Animated background and transitions |
| `stats_tab.py` | Stats tab: facts and charts |
| `genre_service.py` | Genre families and tag classification |
| `genre_pipeline.py` | Engine: looks up each artist and splits the songs. Doesn't depend on Spotify |
| `wikidata_service.py` | Genres from Wikidata, found by Spotify artist ID |
| `musicbrainz_service.py` | Genres from MusicBrainz, looked up in batches |
| `sources_service.py` | Requests, cache and optional sources |
| `spotify_service.py` | Reading and creating playlists, and genres from Spotify |

To change the genres, edit `FAMILIES` in `genre_service.py`. Classification uses rules, not AI models.

Offline tests: `python -m unittest discover tests`

## Known limits

- Genres belong to the artist, not to each song.
- Playlists made by Spotify can't be read through its API. Copy the songs to a playlist of your own.
- MusicBrainz refuses requests when it's busy. Genrer retries, and if that isn't enough you can run the search again without losing what it found.

### Optional sources

Deezer and iTunes are off. [Deezer's terms](https://developers.deezer.com/termsofuse) require its approval, and Apple limits its [search API](https://performance-partners.apple.com/search-api) to promoting its store. If your use allows it, turn them on in `.env` with `GENRER_EXTRA_SOURCES=deezer,itunes`.

## Data and license

The code is under the MIT license. Genres from [Wikidata](https://www.wikidata.org) are in the public domain (CC0). Genre tags from [MusicBrainz](https://musicbrainz.org) are [CC BY-NC-SA 3.0](https://creativecommons.org/licenses/by-nc-sa/3.0/), for non-commercial use only. See also the [privacy policy](PRIVACY.md) and [Spotify's developer policy](https://developer.spotify.com/policy).

Genrer is not affiliated with Spotify.
