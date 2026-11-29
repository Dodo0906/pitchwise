@echo off
cd /d "%~dp0"
python -m pip install --quiet -r requirements.txt
python -m streamlit run app.py --browser.gatherUsageStats false
