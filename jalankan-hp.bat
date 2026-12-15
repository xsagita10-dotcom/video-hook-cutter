@echo off
cd /d "%~dp0"
echo ============================================================
echo  Mode HP (Wi-Fi yang sama)
echo  Di HP, buka browser lalu ketik alamat:  http://IP-LAPTOP:8501
echo  IP laptop Anda (pilih yang diawali 192.168. atau 10.):
ipconfig | findstr /R /C:"IPv4"
echo.
echo  Kalau muncul jendela Windows Firewall, centang "Private networks" lalu Allow.
echo ============================================================
.venv\Scripts\python -m streamlit run app.py --server.address 0.0.0.0 --server.port 8501
pause
