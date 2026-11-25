##بيدير أوامر تيليجرام والأزرار التفاعلية اللي بتوافق أو ترفض أو تعدّل منها البوستا 
##ليه bot.py عامل import لكل الأدوات (LinkedInClient, Writer, RedditClient, StateStore)؟
##لأن bot.py شغال هنا كـ Composition Root (غرفة التجميع) وبيطبق مبدأ Dependency Injection
##هو اللي بينشئ الـ Clients دي، يدير فتحها وقفلها (عشان اتصالات httpx)، ويحقنها جوه Agent.


"""Telegram bot: the human-in-the-loop interface for the agent."""

from __future__ import annotations

import functools
import html
import logging
from typing import Awaitable, Callable

from telegram import InlineKeyboardButton as Btn
from telegram import InlineKeyboardMarkup, LinkPreviewOptions, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from .agent import Agent, UserError
from .config import Settings
from .linkedin import LinkedInClient
from .llm import Writer
from .reddit import RedditClient
from .schedule import format_slot_ar
from .state import Cycle, StateStore, Status

log = logging.getLogger(__name__)

TG_LIMIT = 4000
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)
LINE = "━━━━━━━━━━━━━━"

HELP = """\
🤖 <b>LinkedIn AI Agent</b>

كل أسبوع بدوّر على الويب (Reddit و Hacker News والـ blogs والأخبار) على أهم ترندات الـ AI والـ Software، وأبعتلك مواضيع تختار منها، \
وبعدين أكتبلك البوست بالمصري وتراجعه قبل ما يتنشر على LinkedIn.
الميعاد بيلف كل أسبوع: الأحد، بعده الاتنين، بعده التلات... وساعة مختلفة كل مرة.

<b>إزاي تتعامل معايا</b>
• لما أبعت المواضيع: اضغط رقم، أو اكتب الرقم ومعاه ملاحظاتك (مثلاً <code>2 ركز على الـ security</code>)، أو اكتب موضوع من عندك.
• لما أبعت المسودة: اكتب أي تعديل عايزه كرسالة عادية (مثلاً "قصّره" أو "خلي الـ hook أقوى") وأنا هعدّله.
• مفيش حاجة بتتنشر غير لما تدوس ✅.

<b>الأوامر</b>
/status  الميعاد الجاي وحالة بوست الأسبوع
/run  ابدأ تجهيز البوست الجاي دلوقتي (أو ابعتلي الحالة الحالية تاني)
/skip  مفيش بوست الأسبوع ده
/cancel  الغي أي طلب كتابة مستني رد منك
/help  الرسالة دي
"""

STATUS_AR = {
    Status.AWAITING_TOPIC: "مستني تختار موضوع",
    Status.AWAITING_APPROVAL: "مستني موافقتك على المسودة",
    Status.APPROVED: "متوافق عليه ومستني الميعاد",
    Status.POSTED: "اتنشر",
    Status.SKIPPED: "اتلغى",
    Status.EXPIRED: "انتهى من غير موافقة",
    Status.FAILED: "النشر فشل",
}


def _split(text: str, limit: int = TG_LIMIT) -> list[str]:
    parts, current = [], ""
    for block in text.split("\n\n"):
        candidate = f"{current}\n\n{block}" if current else block
        if len(candidate) <= limit:
            current = candidate
            continue
        if current:
            parts.append(current)
        while len(block) > limit:
            parts.append(block[:limit])
            block = block[limit:]
        current = block
    if current:
        parts.append(current)
    return parts


class TelegramNotifier:
    """Implements agent.Notifier by sending Telegram messages."""

    def __init__(self, app: Application, chat_id: int):
        self.app = app
        self.chat_id = chat_id

    async def _send(self, text: str, markup: InlineKeyboardMarkup | None = None, html_mode=False):
        chunks = _split(text)
        for i, chunk in enumerate(chunks):
            await self.app.bot.send_message(
                self.chat_id,
                chunk,
                parse_mode=ParseMode.HTML if html_mode else None,
                reply_markup=markup if i == len(chunks) - 1 else None,
                link_preview_options=NO_PREVIEW,
            )

    async def info(self, text: str) -> None:
        await self._send(text)

    async def topics(self, cycle: Cycle) -> None:
        w = cycle.week
        by_id = {p.id: p for p in cycle.sources}
        lines = [
            f"🗓️ <b>بوست الأسبوع</b>: هيتنشر {html.escape(format_slot_ar(cycle.slot))}",
            "اختار موضوع (اضغط الرقم)، أو اكتب الرقم ومعاه ملاحظاتك "
            "(مثلاً <code>2 ركز على الـ security</code>)، أو اكتب موضوع من عندك.",
        ]
        for i, t in enumerate(cycle.topics, 1):
            links = " · ".join(
                f'<a href="{html.escape(by_id[s].permalink)}">{html.escape(by_id[s].label)}</a>'
                for s in t.source_ids
                if s in by_id
            )
            lines.append(
                f"<b>{i}. {html.escape(t.title)}</b>  <i>[{html.escape(t.category)}]</i>\n"
                f"{html.escape(t.summary)}\n"
                f"🎯 {html.escape(t.angle)}\n"
                f"📈 {html.escape(t.trend_signal)}" + (f"\n🔗 {links}" if links else "")
            )
        numbers = [Btn(str(i), callback_data=f"pick:{w}:{i - 1}") for i in range(1, len(cycle.topics) + 1)]
        markup = InlineKeyboardMarkup(
            [
                numbers,
                [Btn("🔄 مواضيع تانية", callback_data=f"regen:{w}"),
                 Btn("💡 موضوع من عندي", callback_data=f"custom:{w}")],
                [Btn("📝 هكتب البوست بنفسي", callback_data=f"manual:{w}"),
                 Btn("⏭️ مفيش بوست", callback_data=f"skip:{w}")],
            ]
        )
        await self._send("\n\n".join(lines), markup, html_mode=True)

    async def draft(self, cycle: Cycle) -> None:
        w = cycle.week
        title = cycle.chosen.title if cycle.chosen else ""
        text = (
            f"📝 مسودة بوست الأسبوع (هيتنشر {format_slot_ar(cycle.slot)})\n"
            f"الموضوع: {title}\n{LINE}\n\n{cycle.draft}\n\n{LINE}\n"
            f"{len(cycle.draft or '')} حرف. اكتب أي تعديل عايزه كرسالة عادية وأنا هعدّله."
        )
        rows = [
            [Btn("✅ موافق، انشره في ميعاده", callback_data=f"approve:{w}")],
            [Btn("✏️ عدّل", callback_data=f"edit:{w}"),
             Btn("🔄 نسخة جديدة", callback_data=f"redraft:{w}")],
            [Btn("📋 غيّر الموضوع", callback_data=f"topics:{w}"),
             Btn("📝 هكتبه بنفسي", callback_data=f"manual:{w}")],
            [Btn("🚀 انشر دلوقتي", callback_data=f"now:{w}"),
             Btn("⏭️ مفيش بوست", callback_data=f"skip:{w}")],
        ]
        if cycle.draft_history:
            rows[1].append(Btn("↩️ النسخة اللي قبلها", callback_data=f"undo:{w}"))
        if not cycle.topics:
            rows[2] = rows[2][1:]
        await self._send(text, InlineKeyboardMarkup(rows))

    async def approved(self, cycle: Cycle) -> None:
        w = cycle.week
        markup = InlineKeyboardMarkup(
            [[Btn("🚀 انشر دلوقتي", callback_data=f"now:{w}"),
              Btn("↩️ رجّعه مسودة", callback_data=f"unapprove:{w}")],
             [Btn("⏭️ الغي بوست الأسبوع", callback_data=f"skip:{w}")]]
        )
        await self._send(f"✅ تمام! البوست هيتنشر {format_slot_ar(cycle.slot)}.", markup)

    async def reminder(self, cycle: Cycle) -> None:
        when = format_slot_ar(cycle.slot)
        if cycle.status == Status.AWAITING_TOPIC:
            await self._send(f"⏰ فاضل شوية على ميعاد البوست ({when}) ولسه مختارتش موضوع.")
            await self.topics(cycle)
        else:
            await self._send(
                f"⏰ فاضل شوية على ميعاد البوست ({when}) ولسه موافقتش على المسودة. "
                "لو وافقت بعد الميعاد هنشره على طول."
            )
            await self.draft(cycle)

    async def posted(self, cycle: Cycle, url: str | None) -> None:
        await self._send("🎉 البوست اتنشر على LinkedIn!" + (f"\n{url}" if url else ""))

    async def post_manually(self, cycle: Cycle) -> None:
        await self._send("⏰ ده ميعاد بوست الأسبوع! انسخ النص ده وانشره على LinkedIn 👇")
        await self._send(cycle.draft or "")

    async def failed(self, cycle: Cycle) -> None:
        w = cycle.week
        markup = InlineKeyboardMarkup(
            [[Btn("🔁 جرّب تاني", callback_data=f"retry:{w}"),
              Btn("✅ نشرته بنفسي", callback_data=f"done:{w}")]]
        )
        await self._send(f"❌ النشر على LinkedIn فشل:\n{cycle.error}", markup)


Handler = Callable[[Update, ContextTypes.DEFAULT_TYPE], Awaitable[None]]


class Bot:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.app = (
            Application.builder()
            .token(settings.telegram_bot_token)
            .concurrent_updates(True)
            .post_init(self._post_init)
            .build()
        )
        self.agent: Agent | None = None
        if settings.telegram_chat_id is not None:
            linkedin = (
                LinkedInClient(
                    settings.linkedin_access_token,
                    settings.linkedin_author_urn,
                    settings.linkedin_api_version,
                )
                if settings.linkedin_access_token
                else None
            )
            self.agent = Agent(
                settings=settings,
                store=StateStore(settings.state_file),
                
                ###Groq--------
                writer=Writer(
                    api_key=(
                        settings.groq_api_key
                        if settings.llm_provider == "groq"
                        else settings.anthropic_api_key
                    ),
                    persona=settings.persona,
                    model=(
                        settings.groq_model
                        if settings.llm_provider == "groq"
                        else settings.claude_model
                    ),
                    effort=settings.claude_effort,
                    use_fallbacks=settings.claude_fallbacks,
                    provider=settings.llm_provider,
                ),
                
                
                #writer=Writer(
                #    api_key=settings.anthropic_api_key,
                #    persona=settings.persona,
                #    model=settings.claude_model,
                #    effort=settings.claude_effort,
                #    use_fallbacks=settings.claude_fallbacks,
                #),
                
                
                reddit=RedditClient(
                    settings.reddit_user_agent,
                    settings.reddit_client_id,
                    settings.reddit_client_secret,
                ),
                linkedin=linkedin,
                notifier=TelegramNotifier(self.app, settings.telegram_chat_id),
            )
        self._register()

    # ---------------------------------------------------------------- wiring

    def _register(self) -> None:
        app = self.app
        app.add_handler(CommandHandler("start", self.cmd_start))
        if self.agent is None:
            return
        only_me = filters.Chat(chat_id=self.settings.telegram_chat_id)
        app.add_handler(CommandHandler("help", self._guard(self.cmd_help), filters=only_me))
        app.add_handler(CommandHandler("status", self._guard(self.cmd_status), filters=only_me))
        app.add_handler(CommandHandler("run", self._guard(self.cmd_run), filters=only_me))
        app.add_handler(CommandHandler("skip", self._guard(self.cmd_skip), filters=only_me))
        app.add_handler(CommandHandler("cancel", self._guard(self.cmd_cancel), filters=only_me))
        app.add_handler(CallbackQueryHandler(self._guard(self.on_button)))
        app.add_handler(
            MessageHandler(only_me & filters.TEXT & ~filters.COMMAND, self._guard(self.on_text))
        )
        app.job_queue.run_repeating(self._tick, interval=self.settings.tick_seconds, first=15)

    async def _post_init(self, app: Application) -> None:
        if self.agent is None:
            log.warning("TELEGRAM_CHAT_ID is not set: send /start to the bot to get your chat id.")
            return
        nxt = self.agent.upcoming_slots(1)[0][1]
        await app.bot.send_message(
            self.settings.telegram_chat_id,
            f"🤖 البوت شغال. البوست الجاي: {format_slot_ar(nxt)}\n"
            "هبعتلك المواضيع قبلها بيوم. ابعت /help لو محتاج تعرف الأوامر.",
        )

    def _guard(self, handler: Handler) -> Handler:
        @functools.wraps(handler)
        async def wrapped(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
            chat = update.effective_chat
            if chat is None or chat.id != self.settings.telegram_chat_id:
                if update.callback_query:
                    await update.callback_query.answer()
                return
            try:
                await handler(update, context)
            except UserError as exc:
                await chat.send_message(f"⚠️ {exc}")
            except Exception as exc:  # noqa: BLE001
                log.exception("Handler failed")
                await chat.send_message(f"❌ حصل خطأ: {exc}")

        return wrapped

    async def _tick(self, context: ContextTypes.DEFAULT_TYPE) -> None:
        try:
            await self.agent.tick()
        except Exception as exc:  # noqa: BLE001
            log.exception("Tick failed")
            await context.bot.send_message(self.settings.telegram_chat_id, f"❌ خطأ في الجدولة: {exc}")

    # -------------------------------------------------------------- commands

    async def cmd_start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        chat = update.effective_chat
        if self.settings.telegram_chat_id is None:
            await chat.send_message(
                f"👋 الـ chat id بتاعك هو: <code>{chat.id}</code>\n"
                "حطه في <code>TELEGRAM_CHAT_ID</code> في ملف <code>.env</code> وشغل البوت تاني.",
                parse_mode=ParseMode.HTML,
            )
            return
        if chat.id != self.settings.telegram_chat_id:
            await chat.send_message("البوت ده خاص. 🙂")
            return
        await self.cmd_help(update, context)

    async def cmd_help(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        await update.effective_chat.send_message(HELP, parse_mode=ParseMode.HTML)

    async def cmd_status(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        agent = self.agent
        lines = ["📅 <b>المواعيد الجاية</b>"]
        for week, slot in agent.upcoming_slots(4):
            cyc = agent.state.cycles.get(week)
            state = f" ({STATUS_AR[cyc.status]})" if cyc else ""
            lines.append(f"• {html.escape(format_slot_ar(slot))}{state}")
        for cyc in agent.state.open_cycles():
            lines.append(
                f"\n📌 <b>بوست {html.escape(format_slot_ar(cyc.slot))}</b>\n"
                f"الحالة: {STATUS_AR[cyc.status]}"
                + (f"\nالموضوع: {html.escape(cyc.chosen.title)}" if cyc.chosen else "")
            )
        if agent.state.history:
            lines.append("\n🗂️ <b>آخر بوستات</b>")
            for h in agent.state.history[-3:][::-1]:
                lines.append(f"• {html.escape(h.title)} ({h.posted_at:%d/%m})")
        if self.settings.dry_run:
            lines.append("\n🧪 DRY_RUN شغال: مش هنشر على LinkedIn بجد.")
        await update.effective_chat.send_message(
            "\n".join(lines), parse_mode=ParseMode.HTML, link_preview_options=NO_PREVIEW
        )

    async def cmd_run(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if self.agent.busy:
            await update.effective_chat.send_message("⏳ شغال على حاجة دلوقتي، ثواني وهخلص.")
        await self.agent.run_now()

    async def cmd_skip(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        open_cycles = self.agent.state.open_cycles()
        if not open_cycles:
            raise UserError("مفيش بوست مفتوح دلوقتي.")
        await self.agent.skip(open_cycles[0].week)

    async def cmd_cancel(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        self.agent.clear_pending()
        await update.effective_chat.send_message("👌 اتلغى.")

    # ------------------------------------------------------- buttons & text

    async def on_button(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        agent = self.agent
        if agent.busy:
            await query.answer("⏳ لسه شغال على الطلب اللي قبله، ثواني...", show_alert=False)
            return
        await query.answer()
        action, week_s, *rest = (query.data or "").split(":")
        week = int(week_s)
        chat = update.effective_chat

        # Buttons that start work are removed so a double tap can't run it twice.
        if action in {"pick", "regen", "approve", "now", "redraft", "retry", "skip", "undo"}:
            try:
                await query.edit_message_reply_markup(None)
            except BadRequest:
                pass

        if action == "pick":
            await agent.choose_topic(week, int(rest[0]))
        elif action == "regen":
            await agent.regenerate_topics(week)
        elif action == "custom":
            agent.cycle(week, Status.AWAITING_TOPIC, Status.AWAITING_APPROVAL)
            agent.set_pending(week, "custom_topic")
            await chat.send_message("💡 اكتب الموضوع اللي في دماغك (وأي تفاصيل أو رأي عايز تقوله):")
        elif action == "manual":
            agent.cycle(week)
            agent.set_pending(week, "manual_text")
            await chat.send_message("📝 ابعت نص البوست كامل زي ما عايزه يتنشر:")
        elif action == "edit":
            agent.cycle(week, Status.AWAITING_APPROVAL)
            agent.set_pending(week, "edit")
            await chat.send_message(
                "✏️ اكتب التعديلات اللي عايزها (مثلاً: قصّره، غيّر الـ hook، ضيف مثال عملي، خليه أقل رسمية):"
            )
        elif action == "redraft":
            await agent.redraft(week)
        elif action == "undo":
            await agent.undo(week)
        elif action == "topics":
            cyc = agent.cycle(week, Status.AWAITING_TOPIC, Status.AWAITING_APPROVAL)
            await agent.notifier.topics(cyc)
        elif action == "approve":
            await agent.approve(week)
        elif action == "unapprove":
            await agent.unapprove(week)
        elif action in {"now", "retry"}:
            await agent.publish_now(week)
        elif action == "done":
            await agent.mark_posted_manually(week)
        elif action == "skip":
            await agent.skip(week)

    async def on_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        text = update.message.text or ""
        if self.agent.busy:
            await update.effective_chat.send_message(
                "⏳ لسه شغال على الطلب اللي قبله. ابعت رسالتك تاني بعد ما أخلص."
            )
            return
        handled = await self.agent.handle_text(text)
        if not handled:
            await update.effective_chat.send_message(
                "مفيش حاجة مستنية رد دلوقتي. ابعت /status تشوف الميعاد الجاي، أو /run تبدأ دلوقتي."
            )

    def run(self) -> None:
        self.app.run_polling(allowed_updates=Update.ALL_TYPES)
