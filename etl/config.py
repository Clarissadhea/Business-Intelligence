"""Konfigurasi sumber data, domain nilai, dan ambang aturan kualitas."""
from dataclasses import dataclass


@dataclass(frozen=True)
class SourceSpec:
    name: str
    filename: str
    columns: tuple
    key_col: str
    license: str = ""
    url: str = ""
    is_synthetic: bool = False
    encoding: str = "utf-8-sig"   # utf-8-sig menangani BOM (ditemukan pada file benchmark)


LISTENER_COLS = (
    "listener_id", "age", "country", "platform", "subscription", "top_genre", "top_artist",
    "daily_listening_minutes", "songs_per_day", "playlists_count", "skip_rate_pct",
    "discover_weekly_user", "top_mood", "uses_offline_mode", "podcasts_too",
)

SOURCES = {
    "listener_panel": SourceSpec(
        name="listener_panel", filename="music_streaming_habits_2026.csv",
        columns=LISTENER_COLS, key_col="listener_id", license="CC0",
        url="https://www.kaggle.com/datasets/uditjain13/music-streaming-habits-2026",
        is_synthetic=True),
    "country_ref": SourceSpec(
        name="country_ref", filename="country_reference.csv",
        columns=("country", "iso3", "gdp_per_capita_usd", "gdp_year", "internet_pct",
                 "internet_year", "source"),
        key_col="country", license="CC BY 4.0 (World Bank)",
        url="https://data.worldbank.org/indicator/NY.GDP.PCAP.CD"),
    "artist_ref": SourceSpec(
        name="artist_ref", filename="artist_reference_clean.csv",
        columns=("top_artist", "mb_name", "artist_country", "artist_country_raw", "artist_type",
                 "artist_begin_year", "main_genre", "main_genre_raw", "mb_url", "accessed_date"),
        key_col="top_artist", license="CC0 (data inti MusicBrainz)", url="https://musicbrainz.org/"),
    "benchmark": SourceSpec(
        name="benchmark", filename="time_of_day_benchmark_clean_v2.csv",
        columns=("row_id", "source_id", "source_name", "source_year", "url", "accessed_date",
                 "platform_scope", "metric_type", "source_time_label", "hour_start", "daypart",
                 "finding"),
        key_col="row_id", license="Ringkasan sendiri dari publikasi (lihat kolom source_name)"),
}

# Domain nilai yang dikenal (aturan G2: nilai di luar domain = HALT, referensi diperbarui dulu)
PLATFORMS = {"Amazon Music", "Apple Music", "SoundCloud", "Spotify", "Tidal", "YouTube Music"}
SUBSCRIPTIONS = {"Family", "Free", "Premium", "Student"}
GENRES = {"Afrobeats", "Classical", "Country", "EDM", "Hip-Hop", "Indie", "Jazz", "K-Pop",
          "Lo-fi", "Pop", "R&B", "Rock"}
MOODS = {"Chill", "Energetic", "Focus", "Happy", "Party", "Sad", "Sleep", "Workout"}

# Ambang aturan
QUARANTINE_MAX_PCT = 5.0        # bila baris gagal > 5% pada aturan QUARANTINE -> dinaikkan jadi HALT
AGE_MIN, AGE_MAX = 5, 100
MINUTES_MAX = 1440              # menit dalam sehari
MPS_WARN_ABOVE = 10.0           # menit per lagu di atas ini = outlier (flag, bukan dibuang)
STUDENT_AGE_MIN, STUDENT_AGE_MAX = 16, 30
HEAVY_LISTENER_QUANTILE = 0.75
RESIDUAL_Z_CUT = 3.0            # |z| robust residual regresi menit~lagu di atas ini = anomali (WARN)

DAYPARTS = [("dini hari", 0, 4), ("pagi", 5, 10), ("siang", 11, 14), ("sore", 15, 18), ("malam", 19, 23)]
COUNTRY_NAME_MAP = {"United States": "USA", "United Kingdom": "UK"}
INDICATORS = [
    ("NY.GDP.PCAP.CD", "PDB per kapita (US$ harga berjalan)", "US$", "World Bank WDI"),
    ("IT.NET.USER.ZS", "Pengguna internet (% populasi)", "%", "World Bank WDI (ITU)"),
]


class PipelineHalt(Exception):
    """Pipeline dihentikan oleh quality gate atau kegagalan yang tidak dapat dipulihkan."""

    def __init__(self, gate, rule_id, message):
        super().__init__(f"[{gate}/{rule_id}] {message}")
        self.gate, self.rule_id, self.message = gate, rule_id, message


class SourceMissingError(FileNotFoundError):
    """Berkas sumber belum tersedia di landing (dapat dicoba ulang)."""
