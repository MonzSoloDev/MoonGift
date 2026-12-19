"""Moon Gift: penerjemah gift TikTok Live menjadi command Minecraft (RCON).

Modul-modul di dalam paket ini dipisah berdasarkan tugas:
- ``config``       : membaca settings.json
- ``rules``        : aturan gift -> command
- ``rcon_client``  : mengirim command ke Minecraft
- ``engine``       : menerima event TikTok lalu menjalankan aturan
- ``api`` / ``cli`` / ``desktop`` : tampilan/antarmuka pengguna
"""

__version__ = "1.0.0"
