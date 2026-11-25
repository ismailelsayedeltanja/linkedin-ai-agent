python -m venv .linkedin  :  Create  V_env
.\.venv\Scripts\Activate.ps1 : Activate V_env 
pip install -r requirements.txt   :   install requirements
python -c "from linkedin_agent.config import load_settings; s = load_settings(); print(s.llm_provider, s.groq_model)"  : بيفحص الكود قرا Groq ولا لا 
python -c "import os; os.environ.update({'TELEGRAM_BOT_TOKEN':'test','LLM_PROVIDER':'groq','GROQ_API_KEY':'gsk_test'}); from linkedin_agent.config import load_settings; s = load_settings(None); print(s.llm_provider, s.groq_model)"  :  اختبار التعديلات 
