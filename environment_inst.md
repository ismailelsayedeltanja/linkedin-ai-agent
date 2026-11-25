python -m venv .linkedin  :  Create  V_env
.\.venv\Scripts\Activate.ps1 : Activate V_env 
pip install -r requirements.txt   :   install requirements
python -c "from linkedin_agent.config import load_settings; s = load_settings(); print(s.llm_provider, s.groq_model)"  : بيفحص الكود قرا Groq ولا لا 
python -c "import os; os.environ.update({'TELEGRAM_BOT_TOKEN':'test','LLM_PROVIDER':'groq','GROQ_API_KEY':'gsk_test'}); from linkedin_agent.config import load_settings; s = load_settings(None); print(s.llm_provider, s.groq_model)"  :  اختبار التعديلات 



فحص الكود كله والإعدادات (Syntax + Imports + .env):
python -c "from linkedin_agent.config import load_settings; from linkedin_agent.bot import Bot; s = load_settings(); print('OK:', s.llm_provider, '|', s.groq_model, '| dry_run:', s.dry_run, '| chat_id:', s.telegram_chat_id)"


اختبار اتصال حي بـ Groq API:
python -c "import asyncio; from linkedin_agent.config import load_settings; from linkedin_agent.llm import Writer; s = load_settings(); w = Writer(s.groq_api_key, s.persona, model=s.groq_model, provider='groq'); print(asyncio.run(w._call_groq('Reply with one word.', 'Say OK')))"