# Import all handler modules to register them with dispatcher
from . import staff_panel
from . import support_handlers  # reply/savol rejimi boshqalardan oldin
from . import user_registration
from . import course_onboarding  # support kursga qabul (qo'shimcha telefon, a'zolik tekshiruvi)
from . import task_handlers
from . import admin_course_tools  # 📡 guruhlar, 📖 kitoblar, 📋 holatlar (admin menyu)
from . import admin_handlers
from . import group_handlers
from . import stream_admin
from . import rating_handler
from . import site_login_handler  # 🔗 Saytga kirish (bot orqali login)
from . import mock_test_handler  # 🧮 Mock test yechish -> @MilliyRash_bot havolasi
from . import attendance_handler
from . import payment_handlers
# join_request_handler o'chirildi (aiogram 2.x qo'llab-quvvatlamaydi)
from . import help
from . import echo

# Yangi: multi-source birlashtirilgan PDF hisobot
from . import merged_report_handlers

# Scheduled tasks are imported separately where needed
# from . import scheduled_tasks

# DOIM ENG OXIRIDA: boshqa hech bir handler ushlamagan xabarlar → operatorga
from . import start_hint  # /start xato yozilganda to'g'risini ko'rsatadi
from . import support_catchall
