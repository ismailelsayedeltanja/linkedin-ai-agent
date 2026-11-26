python -m venv .linkedin  :  Create  V_env
.\.venv\Scripts\Activate.ps1 : Activate V_env 
pip install -r requirements.txt   :   install requirements
python -c "from linkedin_agent.config import load_settings; s = load_settings(); print(s.llm_provider, s.groq_model)"  : بيفحص الكود قرا Groq ولا لا 
python -c "import os; os.environ.update({'TELEGRAM_BOT_TOKEN':'test','LLM_PROVIDER':'groq','GROQ_API_KEY':'gsk_test'}); from linkedin_agent.config import load_settings; s = load_settings(None); print(s.llm_provider, s.groq_model)"  :  اختبار التعديلات 



فحص الكود كله والإعدادات (Syntax + Imports + .env):
python -c "from linkedin_agent.config import load_settings; from linkedin_agent.bot import Bot; s = load_settings(); print('OK:', s.llm_provider, '|', s.groq_model, '| dry_run:', s.dry_run, '| chat_id:', s.telegram_chat_id)"


اختبار اتصال حي بـ Groq API:
python -c "import asyncio; from linkedin_agent.config import load_settings; from linkedin_agent.llm import Writer; s = load_settings(); w = Writer(s.groq_api_key, s.persona, model=s.groq_model, provider='groq'); print(asyncio.run(w._call_groq('Reply with one word.', 'Say OK')))"


احفظ اعدادات التصليح علي git 
git commit -am "fix: resolve syntax, indentation and update Groq default model"


شغل البوت
python -m linkedin_agent


لينك البوت 
https://t.me/my_linkedinss_helper_bot


git status : اتأكد الأول إن المشروع متعرف عليه Git
git checkout git branch-b dev : اعمل البرانش الجديد وانقل عليه في خطوة واحدة سمّيه مثلاً dev
git branch : اتأكد إنك بقيت واقف عليه (هتلاقي جنبه نجمة * ولونه أخضر)
cd ..  : ارجع خطوه لورا 
dir  : اعرف الملفات والمعلومات 
Get-Content requirements.txt  :  لو عاوز تعرف المكتبات الي اتبني عليهاالايجنت 
git add .  :  بحفظ كل الملفات الي انشاتها للمشروع 
git commit -m "initial setup on dev branch"  : اعمل اول كومت لاول تعديل 

git status  :  بتاكد ان الدنيا تمام بعد ما اخلص 
علامة && في التيرمينال معناها: نفّذ الأمر الأول، ولو نجح نفّذ التاني فوراً


ده بنكتبه لم نحب نشوف كل سطر  امبورت في الكود
Select-String -Path linkedin_agent\*.py -Pattern "^(import |from )"

##############################################
Telegram

My LinkedIn Agent
my_linkedin_helper_bot
my_linkedinss_helper_bot

