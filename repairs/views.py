import re
import os
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.contrib.auth import login, logout, authenticate
from django.contrib.auth.models import User
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.http import JsonResponse, Http404
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST, require_GET
from django.conf import settings
from datetime import datetime, timedelta
from .models import DoneWork, RepairOrder, ZapchastItem, Shop, ShopProfile, LabelPrintJob
from .forms import DoneWorkForm, RepairOrderForm
from .templatetags.repair_filters import money_dot_uz, phone_digits

PER_PAGE = 100


def _money_label(value):
    return money_dot_uz(value) if value is not None and value != '' else ''


def _phone_label(value):
    return phone_digits(value) if value else ''


def _agent_token_ok(request):
    # Avvalo container .env (ishonchliroq); settings.py gitignore bo'lishi mumkin
    expected = (
        os.environ.get('PRINT_AGENT_TOKEN', '')
        or getattr(settings, 'PRINT_AGENT_TOKEN', '')
        or ''
    ).strip().strip('"').strip("'")
    if not expected:
        return False, 'missing'
    got = (
        request.headers.get('X-Print-Token')
        or request.META.get('HTTP_X_PRINT_TOKEN')
        or request.GET.get('token')
        or request.POST.get('token')
        or ''
    ).strip().strip('"').strip("'")
    if not got:
        return False, 'empty'
    if got != expected:
        return False, 'mismatch'
    return True, 'ok'


def _agent_auth_response(request):
    ok, reason = _agent_token_ok(request)
    if ok:
        return None
    if reason == 'missing':
        return JsonResponse({
            'ok': False,
            'error': 'Unauthorized',
            'detail': 'Serverda PRINT_AGENT_TOKEN yo\'q. .env ga yozib docker compose up -d --force-recreate qiling.',
        }, status=401)
    if reason == 'empty':
        return JsonResponse({
            'ok': False,
            'error': 'Unauthorized',
            'detail': 'So\'rovda token yo\'q (X-Print-Token header).',
        }, status=401)
    return JsonResponse({
        'ok': False,
        'error': 'Unauthorized',
        'detail': 'Token mos kelmadi. .env dagi PRINT_AGENT_TOKEN bilan bir xil yozing.',
        'hint': {
            'expected_len': len((
                os.environ.get('PRINT_AGENT_TOKEN', '')
                or getattr(settings, 'PRINT_AGENT_TOKEN', '')
                or ''
            ).strip()),
            'got_len': len((
                request.headers.get('X-Print-Token')
                or request.META.get('HTTP_X_PRINT_TOKEN')
                or request.GET.get('token')
                or request.POST.get('token')
                or ''
            ).strip()),
        },
    }, status=401)


def _serialize_print_job(job):
    import json
    payload = {}
    if job.payload:
        try:
            payload = json.loads(job.payload)
        except Exception:
            payload = {}
    return {
        'id': job.pk,
        'job_kind': getattr(job, 'job_kind', None) or 'label',
        'printer_target': getattr(job, 'printer_target', None) or 'label',
        'mode': job.mode,
        'status': job.status,
        'phone_model': job.phone_model or '',
        'required_parts': job.required_parts or '',
        'client_phone': job.client_phone or '',
        'client_name': job.client_name or '',
        'repair_cost': job.repair_cost or '',
        'deposit_amount': job.deposit_amount or '',
        'order_created_at': job.order_created_at.isoformat() if job.order_created_at else None,
        'printed_at_client': job.printed_at_client.isoformat() if job.printed_at_client else None,
        'created_at': job.created_at.isoformat() if job.created_at else None,
        'payload': payload,
    }


def _order_text_search(q):
    """Model/nomer qidiruvi.
    Harf bo'lsa (masalan A32) — faqat model.
    Faqat raqam/bo'shliq bo'lsa — model + telefon nomer.
    """
    q = (q or '').strip()
    if not q:
        return Q()
    if any(ch.isalpha() for ch in q):
        return Q(phone_model__icontains=q)
    digits = ''.join(ch for ch in q if ch.isdigit())
    cond = Q(phone_model__icontains=q)
    if digits:
        cond |= Q(client_phone__icontains=digits)
    return cond


def _parse_required_parts(required_parts_str):
    """Parse 'ekran x 2, batareya' -> [(name, qty), ...]"""
    result = []
    for part in [p.strip() for p in (required_parts_str or '').split(',') if p.strip()]:
        m = re.search(r'\s+x\s*(\d+)\s*$', part, re.IGNORECASE)
        if m:
            name = part[:m.start()].strip()
            qty = int(m.group(1))
        else:
            name = part
            qty = 1
        if name:
            result.append((name, max(1, qty)))
    return result


def _required_parts_with_screen_type(order):
    """Zapchast olib kelish kerak va ekran turi tanlangan bo'lsa: qo'yilish kerak bo'lgan zapchast oldin, keyin vergul bilan ekran turi (masalan LCD, KAIKU)."""
    if not order.zapchast_olib_kelish_kerak or not order.screen_type:
        return order.required_parts or ''
    screen_label = order.get_screen_type_display()
    parts = [p.strip() for p in (order.required_parts or '').split(',') if p.strip()]
    screen_choices = dict(RepairOrder.SCREEN_TYPE_CHOICES)
    parts = [p for p in parts if p not in screen_choices.values()]
    if not parts:
        return screen_label
    return ', '.join(parts) + ', ' + screen_label


def _extract_part_names(required_parts_str):
    """Parse 'ekran x 2, batareya, LCD' -> ['ekran', 'batareya', 'LCD']"""
    names = []
    for part in [p.strip() for p in (required_parts_str or '').split(',') if p.strip()]:
        m = re.search(r'\s+x\s*(\d+)\s*$', part, re.IGNORECASE)
        name = part[:m.start()].strip() if m else part.strip()
        if name:
            names.append(name)
    return names


def login_view(request):
    """Kirish - bosh sahifa. Login/parol bo'lsa kirish."""
    if request.user.is_authenticated and ShopProfile.objects.filter(user=request.user).exists():
        next_url = request.GET.get('next') or request.POST.get('next', 'repairs:order_list')
        return redirect(next_url)
    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password', '')
        remember_me = request.POST.get('remember_me') == 'on'
        user = authenticate(request, username=username, password=password)
        if user:
            if not user.is_active:
                messages.error(request, 'Hisobingiz admin tomonidan tasdiqlanmagan. Kuting.')
                return render(request, 'repairs/login.html', {'no_profile': False})
            login(request, user)
            if remember_me:
                request.session.set_expiry(60 * 60 * 24 * 30)  # 30 kun eslab qolish
            else:
                request.session.set_expiry(0)  # Brauzer yopilganda chiqish
            if ShopProfile.objects.filter(user=user).exists():
                next_url = request.POST.get('next') or request.GET.get('next', 'repairs:order_list')
                return redirect(next_url)
            logout(request)
            return render(request, 'repairs/login.html', {'no_profile': True})
        else:
            messages.error(request, 'Login yoki parol noto\'g\'ri.')
    no_profile = request.user.is_authenticated and not ShopProfile.objects.filter(user=request.user).exists()
    return render(request, 'repairs/login.html', {'no_profile': no_profile})


def logout_view(request):
    """Chiqish"""
    logout(request)
    return redirect('repairs:login')


def register_disabled(request):
    """Ro'yxatdan o'tish o'chirilgan. Userlarni faqat admin yaratadi."""
    raise Http404("Ro'yxatdan o'tish o'chirilgan.")


def custom_404(request, exception):
    """Default 404 sahifa (productionda)."""
    return render(request, '404.html', status=404)


def register_view(request):
    """Yangi ustaxona ro'yxatdan o'tish. Parol ixtiyoriy (123 ham bo'ladi). Admin tasdiqlagach kirish mumkin."""
    if request.user.is_authenticated and ShopProfile.objects.filter(user=request.user).exists():
        return redirect('repairs:order_list')
    if request.method == 'POST':
        shop_name = request.POST.get('shop_name', '').strip()
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password', '')
        if not shop_name or not username or not password:
            messages.error(request, 'Barcha maydonlarni to\'ldiring.')
        elif User.objects.filter(username=username).exists():
            messages.error(request, 'Bu login allaqachon band.')
        else:
            shop = Shop.objects.create(name=shop_name)
            user = User.objects.create_user(username=username, password=password, is_active=False)
            ShopProfile.objects.create(user=user, shop=shop)
            messages.success(request, f'Ro\'yxatdan o\'tdingiz! Admin tasdiqlagach kirishingiz mumkin.')
            return redirect('repairs:login')
    return render(request, 'repairs/register.html')


def autocomplete(request):
    """Avtomatik to'ldirish - telefon modeli va zapchast uchun oldingi qiymatlardan"""
    field = request.GET.get('field', '')
    q = (request.GET.get('q') or '').strip()
    if not field or len(q) < 1:
        return JsonResponse({'results': []})

    results = []
    q_lower = q.lower()

    shop = getattr(request, 'shop', None)
    if not shop:
        return JsonResponse({'results': []})

    if field == 'phone_model':
        models = RepairOrder.objects.filter(
            shop=shop, phone_model__icontains=q
        ).values_list('phone_model', flat=True).distinct()[:20]
        results = list(models)

    elif field == 'required_parts':
        seen = set()
        # ZapchastItem dan
        for name in ZapchastItem.objects.filter(shop=shop, name__icontains=q).values_list('name', flat=True).distinct()[:30]:
            if name and name.lower() not in seen:
                seen.add(name.lower())
                results.append(name)
        # RepairOrder.required_parts dan
        for rp in RepairOrder.objects.filter(shop=shop).exclude(required_parts='').values_list('required_parts', flat=True)[:500]:
            for name in _extract_part_names(rp):
                if q_lower in name.lower() and name.lower() not in seen:
                    seen.add(name.lower())
                    results.append(name)
        results = results[:20]

    return JsonResponse({'results': results})


def reminders_due(request):
    """Eslatmalar: vaqt keldi (shop bo'yicha)."""
    shop = getattr(request, 'shop', None)
    if not shop:
        return JsonResponse({'results': []})
    now = timezone.now()
    qs = RepairOrder.objects.filter(
        shop=shop,
        remind_at__isnull=False,
        remind_at__lte=now,
        reminder_fired_at__isnull=True,
    ).order_by('remind_at')[:20]
    results = []
    for o in qs:
        results.append({
            'id': o.pk,
            'phone_model': o.phone_model,
            'required_parts': o.required_parts or '',
            'client_name': o.client_name or '',
            'client_phone': o.client_phone or '',
            'remind_at': o.remind_at.isoformat() if o.remind_at else None,
        })
    return JsonResponse({'results': results})


def reminders_ack(request):
    """Eslatma berildi deb belgilash (qayta-qayta chiqmasin)."""
    if request.method != 'POST':
        return JsonResponse({'ok': False}, status=405)
    shop = getattr(request, 'shop', None)
    if not shop:
        return JsonResponse({'ok': False}, status=403)
    try:
        rid = int(request.POST.get('id', '0'))
    except (ValueError, TypeError):
        rid = 0
    if not rid:
        return JsonResponse({'ok': False}, status=400)
    now = timezone.now()
    updated = RepairOrder.objects.filter(shop=shop, pk=rid, reminder_fired_at__isnull=True).update(reminder_fired_at=now)
    return JsonResponse({'ok': bool(updated)})


def order_list(request):
    """Ta'mirlanayotgan buyurtmalar ro'yxati"""
    q = (request.GET.get('q') or '').strip()
    tab = request.GET.get('tab', 'bugungi')
    if tab not in ('bugungi', 'barchasi'):
        tab = 'bugungi'

    today = timezone.now().date()
    yesterday = today - timedelta(days=1)

    in_progress_orders = RepairOrder.objects.filter(shop=request.shop, status='in_progress')
    # Bugungi: faqat bugun; qidiruv bo'lsa — barcha buyurtmalar ichidan
    if tab == 'bugungi' and not q:
        in_progress_orders = in_progress_orders.filter(created_at__date=today)
    if q:
        in_progress_orders = in_progress_orders.filter(_order_text_search(q))
    in_progress_orders = in_progress_orders.order_by('-created_at')

    # Kun bo'yicha guruhlash: Barchasi yoki qidiruv natijasi
    group_by_day = tab == 'barchasi' or bool(q)

    page_obj = None
    if tab == 'barchasi' or q:
        paginator = Paginator(in_progress_orders, PER_PAGE)
        page_obj = paginator.get_page(request.GET.get('page', 1))
        orders = page_obj.object_list
    else:
        orders = in_progress_orders

    return render(request, 'repairs/order_list.html', {
        'orders': orders,
        'page_obj': page_obj,
        'tab': tab,
        'group_by_day': group_by_day,
        'today': today,
        'yesterday': yesterday,
        'q': q,
    })


def ready_phones_list(request):
    """Tayyor bo'lgan telefonlar ro'yxati"""
    q = (request.GET.get('q') or '').strip()
    ready_orders = RepairOrder.objects.filter(shop=request.shop, status='ready')
    if q:
        ready_orders = ready_orders.filter(_order_text_search(q))
    ready_orders = ready_orders.order_by('-ready_at', '-id')
    paginator = Paginator(ready_orders, PER_PAGE)
    page_obj = paginator.get_page(request.GET.get('page', 1))
    return render(request, 'repairs/ready_phones_list.html', {
        'ready_orders': page_obj.object_list,
        'page_obj': page_obj,
        'q': q,
    })


def debtors_list(request):
    """Qarzdorlar ro'yxati - olib ketilgan va qarzdor belgilangan buyurtmalar"""
    q = (request.GET.get('q') or '').strip()
    debtors = RepairOrder.objects.filter(shop=request.shop, status='completed', has_debt=True)
    if q:
        debtors = debtors.filter(_order_text_search(q))
    debtors = debtors.order_by('-created_at')
    paginator = Paginator(debtors, PER_PAGE)
    page_obj = paginator.get_page(request.GET.get('page', 1))
    today = timezone.now().date()
    return render(request, 'repairs/debtors_list.html', {
        'debtors': page_obj.object_list,
        'page_obj': page_obj,
        'today': today,
        'q': q,
    })


def order_history(request):
    """Istoriya - olib ketilgan telefonlar yoki zapchastlar (tab bo'yicha).
    Default: Olib ketilgan telefonlar. Zapchastlar tab: faqat zapchastlar istoriyasi."""
    tab = request.GET.get('tab', 'phones')
    if tab not in ('phones', 'zapchast'):
        tab = 'phones'
    q = (request.GET.get('q') or '').strip()
    today = timezone.now().date()
    yesterday = today - timedelta(days=1)
    if tab == 'zapchast':
        zapchast_items = ZapchastItem.objects.filter(shop=request.shop, archived=True)
        if q:
            zapchast_items = zapchast_items.filter(
                Q(phone_model__icontains=q) |
                Q(name__icontains=q) |
                Q(repair_order__phone_model__icontains=q)
            )
        zapchast_items = zapchast_items.order_by('-done_at', '-created_at')
        paginator = Paginator(zapchast_items, PER_PAGE)
        page_obj = paginator.get_page(request.GET.get('page', 1))
        return render(request, 'repairs/order_history.html', {
            'orders': [],
            'zapchast_history': page_obj.object_list,
            'page_obj': page_obj,
            'tab': tab,
            'today': today,
            'yesterday': yesterday,
            'q': q,
        })
    else:
        completed_orders = RepairOrder.objects.filter(shop=request.shop, status='completed')
        if q:
            completed_orders = completed_orders.filter(_order_text_search(q))
        completed_orders = completed_orders.order_by('-completed_at', '-created_at')
        paginator = Paginator(completed_orders, PER_PAGE)
        page_obj = paginator.get_page(request.GET.get('page', 1))
        return render(request, 'repairs/order_history.html', {
            'orders': page_obj.object_list,
            'zapchast_history': [],
            'page_obj': page_obj,
            'tab': tab,
            'today': today,
            'yesterday': yesterday,
            'q': q,
        })


def order_mark_ready(request, pk):
    """Ta'mirni tugatish - tayyor qilish (Tuzaldi bosilganda)"""
    order = get_object_or_404(RepairOrder, shop=request.shop, pk=pk)
    if order.status == 'in_progress':
        order.status = 'ready'
        order.ready_at = timezone.now()
        order.save()
        messages.success(request, 'Ta\'mir tugatildi! Telefon tayyor bo\'lganlar ro\'yxatiga qo\'shildi.')
    return redirect('repairs:order_list')


def order_mark_completed(request, pk):
    """Olib ketildi - mijoz telefonni oldi (modal yoki sahifa orqali)"""
    order = get_object_or_404(RepairOrder, shop=request.shop, pk=pk)
    if order.status != 'ready':
        return redirect('repairs:ready_phones_list')
    
    if request.method == 'POST':
        user_notes = request.POST.get('handover_notes', '').strip()
        has_debt = request.POST.get('has_debt') == 'on'
        debt_deadline = request.POST.get('debt_deadline', '').strip()
        if has_debt:
            order.handover_notes = 'To\'lovga qarz' + (' - ' + user_notes if user_notes else '')
        else:
            if order.repair_cost is not None:
                amt = int(order.repair_cost)
                order.handover_notes = f"To'lov {amt:,}"
            else:
                order.handover_notes = "To'lov"
        order.has_debt = has_debt
        if has_debt and debt_deadline:
            try:
                from datetime import datetime
                order.debt_deadline = datetime.strptime(debt_deadline, '%Y-%m-%d').date()
            except (ValueError, TypeError):
                order.debt_deadline = None
        else:
            order.debt_deadline = None
        order.status = 'completed'
        order.completed_at = timezone.now()
        order.save()
        if has_debt:
            messages.success(request, 'Telefon olib ketildi! Qarzdorlar ro\'yxatiga qo\'shildi.')
        else:
            messages.success(request, 'Telefon olib ketildi! Arxivga qo\'shildi.')
        return redirect('repairs:ready_phones_list')
    
    return render(request, 'repairs/order_complete_confirm.html', {'order': order})


def order_return_to_progress(request, pk):
    """Tayyor bo'lgan telefonlardan buyurtmalarga orqaga qaytarish (adashib Tuzaldi bosilganda)."""
    order = get_object_or_404(RepairOrder, shop=request.shop, pk=pk)
    if order.status != 'ready':
        return redirect('repairs:ready_phones_list')
    order.status = 'in_progress'
    order.ready_at = None
    order.save()
    messages.success(request, 'Buyurtma yana ta\'mirlanmoqda ro\'yxatiga qaytarildi.')
    return redirect('repairs:ready_phones_list')


def order_return_to_ready(request, pk):
    """Istoriyadan (olib ketilgan) tayyor bo'lgan telefonlar ro'yxatiga orqaga qaytarish."""
    order = get_object_or_404(RepairOrder, shop=request.shop, pk=pk)
    if order.status != 'completed':
        return redirect('repairs:order_history')
    order.status = 'ready'
    order.completed_at = None
    order.has_debt = False
    order.debt_deadline = None
    order.handover_notes = ''
    order.save()
    messages.success(request, 'Buyurtma tayyor bo\'lgan telefonlar ro\'yxatiga qaytarildi.')
    return redirect('repairs:order_history')


def order_create(request):
    """Yangi buyurtma qo'shish"""
    if request.method == 'POST':
        form = RepairOrderForm(request.POST)
        if form.is_valid():
            order = form.save(commit=False)
            order.shop = request.shop
            if order.zapchast_olib_kelish_kerak:
                order.required_parts = _required_parts_with_screen_type(order)
            order.save()
            if order.zapchast_olib_kelish_kerak and order.required_parts:
                ZapchastItem.objects.create(shop=request.shop, name=order.required_parts, quantity=1, phone_model=order.phone_model, repair_order=order)
            messages.success(request, 'Buyurtma muvaffaqiyatli qo\'shildi!')
            return redirect('repairs:order_list')
        else:
            messages.error(request, 'Xatolik! Ma\'lumotlarni tekshiring.')
    else:
        form = RepairOrderForm()
    
    return render(request, 'repairs/order_form.html', {'form': form, 'title': 'Yangi buyurtma'})


def order_detail(request, pk):
    """Buyurtma tafsilotlari"""
    order = get_object_or_404(RepairOrder, shop=request.shop, pk=pk)
    today = timezone.now().date()
    return render(request, 'repairs/order_detail.html', {'order': order, 'today': today})


def order_print(request, pk):
    """Buyurtmani POS58 printer uchun pechat"""
    order = get_object_or_404(RepairOrder, shop=request.shop, pk=pk)
    return render(request, 'repairs/order_print.html', {'order': order})


def order_label_print(request, pk):
    """XP-T361U 40x30mm etiketka — tur tanlash va server navbatiga yuborish"""
    order = get_object_or_404(RepairOrder, shop=request.shop, pk=pk)
    return render(request, 'repairs/order_label_print.html', {'order': order})


def custom_label_print(request):
    """Sozlamalar — 7 ta erkin qator + etiketka pechat"""
    return render(request, 'repairs/custom_label_print.html')


@require_POST
def custom_label_queue(request):
    """Erkin etiketka — 7 qator + chop vaqti, T361U navbati"""
    import json
    lines = []
    for i in range(1, 8):
        val = (request.POST.get(f'line{i}') or '').strip()
        if val:
            lines.append(val[:120])
    if not lines:
        return JsonResponse({'ok': False, 'error': "Kamida 1 ta qator to'ldiring"}, status=400)

    now = timezone.now()
    job = LabelPrintJob.objects.create(
        shop=request.shop,
        repair_order=None,
        job_kind='custom',
        printer_target='label',
        mode='oddiy',
        status='pending',
        phone_model=lines[0][:200],
        printed_at_client=now,
        payload=json.dumps({'lines': lines}, ensure_ascii=False),
    )
    return JsonResponse({'ok': True, 'job_id': job.pk, 'job_kind': 'custom'})


@require_POST
def label_print_queue(request, pk):
    """Brauzerdan etiketka pechatini server navbatiga qo'yish"""
    import json
    order = get_object_or_404(RepairOrder, shop=request.shop, pk=pk)
    mode = (request.POST.get('mode') or 'oddiy').strip()
    if mode not in ('oddiy', 'tuzalgan', 'tuzalmagan'):
        return JsonResponse({'ok': False, 'error': 'Noto\'g\'ri rejim'}, status=400)

    lines = []
    for i in range(1, 13):
        val = (request.POST.get(f'line{i}') or '').strip()
        if val:
            lines.append(val[:120])

    now = timezone.now()
    payload = {'lines': lines} if lines else {}

    # Snapshot — eski agent payload.lines o'qimasa ham to'liq chiqsin
    if lines:
        phone_model = lines[0]
        required_parts = ''
        client_phone = ''
        client_name = ''
        repair_cost = ''
        deposit_amount = ''
        for t in lines[1:]:
            low = t.lower()
            if low.startswith('narxi:'):
                repair_cost = t.split(':', 1)[-1].strip()
            elif low.startswith('berildi:'):
                deposit_amount = t.split(':', 1)[-1].strip()
            elif not client_phone and t.replace('+', '').replace(' ', '').isdigit():
                client_phone = t
            elif not required_parts:
                required_parts = t
            elif not client_name:
                client_name = t
            else:
                # qo'shimcha matn — required_parts ga qo'shamiz
                required_parts = (required_parts + ' | ' + t) if required_parts else t
    else:
        phone_model = order.phone_model or ''
        required_parts = order.required_parts or ''
        client_phone = _phone_label(order.client_phone)
        client_name = order.client_name or ''
        repair_cost = _money_label(order.repair_cost)
        deposit_amount = _money_label(order.deposit_amount)

    job = LabelPrintJob.objects.create(
        shop=request.shop,
        repair_order=order,
        job_kind='label',
        printer_target='label',
        mode=mode,
        status='pending',
        phone_model=phone_model[:200],
        required_parts=required_parts[:300],
        client_phone=client_phone[:20],
        client_name=client_name[:200],
        repair_cost=repair_cost[:40],
        deposit_amount=deposit_amount[:40],
        order_created_at=order.created_at,
        printed_at_client=now,
        payload=json.dumps(payload, ensure_ascii=False) if payload else '',
    )
    # Ro'yxat rangi: tuzalgan=yashil, tuzalmagan=qizil, oddiy=odatiy
    order.label_print_mark = mode if mode in ('tuzalgan', 'tuzalmagan') else ''
    order.save(update_fields=['label_print_mark'])
    return JsonResponse({'ok': True, 'job_id': job.pk, 'mode': job.mode, 'job_kind': 'label', 'label_print_mark': order.label_print_mark})


@require_POST
def order_set_label_print_mark(request, pk):
    """Lokal pechat yoki rangni tozalash — label_print_mark"""
    order = get_object_or_404(RepairOrder, shop=request.shop, pk=pk)
    mode = (request.POST.get('mode') or '').strip()
    if mode not in ('', 'oddiy', 'tuzalgan', 'tuzalmagan'):
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return JsonResponse({'ok': False, 'error': "Noto'g'ri rejim"}, status=400)
        messages.error(request, "Noto'g'ri rejim")
        return redirect('repairs:order_list')
    order.label_print_mark = mode if mode in ('tuzalgan', 'tuzalmagan') else ''
    order.save(update_fields=['label_print_mark'])
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'ok': True, 'label_print_mark': order.label_print_mark})
    return redirect('repairs:order_list')


@require_POST
def receipt_print_queue(request):
    """Vizitka / karta / zapchast — XP-80 (receipt) printer navbati"""
    import json
    kind = (request.POST.get('kind') or '').strip()
    if kind not in ('vizitka', 'carta', 'zapchast'):
        return JsonResponse({'ok': False, 'error': 'Noto\'g\'ri tur'}, status=400)

    payload = {}
    phone_model = ''
    if kind == 'zapchast':
        ids_raw = (request.POST.get('ids') or '').strip()
        pk_list = []
        for part in ids_raw.split(','):
            part = part.strip()
            if part.isdigit():
                pk_list.append(int(part))
        items = ZapchastItem.objects.filter(shop=request.shop, pk__in=pk_list, archived=False)
        if not items.exists():
            # ids bo'sh bo'lsa — barcha aktiv
            if not pk_list:
                items = ZapchastItem.objects.filter(shop=request.shop, archived=False)
            else:
                return JsonResponse({'ok': False, 'error': 'Zapchast tanlanmagan'}, status=400)
        payload_items = []
        for it in items:
            pm = it.phone_model or (it.repair_order.phone_model if it.repair_order_id else '') or ''
            payload_items.append({
                'phone_model': pm,
                'name': it.name or '',
                'quantity': int(it.quantity or 1),
            })
        if not payload_items:
            return JsonResponse({'ok': False, 'error': "Ro'yxat bo'sh"}, status=400)
        payload = {'items': payload_items}
        phone_model = f"Zapchast {len(payload_items)} ta"
    elif kind == 'vizitka':
        payload = {
            'name': 'МИРКОМИЛ',
            'phone': '90 328-33-13',
            'telegram': '@NFIX_SERVICE',
            'note': "Bizning telegram kanalga obuna bo‘lishni unutmang!",
            'logo_url': request.build_absolute_uri('/static/img/nfix_logo.png'),
            'qr_url': request.build_absolute_uri('/static/img/nfix_telegram_qr.png'),
        }
        phone_model = 'Vizitka'
    else:  # carta
        payload = {
            'label': 'Karta Raqami',
            'number': '5614682915889978',
            'name': "Tojiboyev Ikrom Zafar o'g'li",
        }
        phone_model = 'Karta'

    job = LabelPrintJob.objects.create(
        shop=request.shop,
        job_kind=kind,
        printer_target='receipt',
        mode='oddiy',
        status='pending',
        phone_model=phone_model,
        printed_at_client=timezone.now(),
        payload=json.dumps(payload, ensure_ascii=False),
    )
    return JsonResponse({'ok': True, 'job_id': job.pk, 'job_kind': kind, 'printer_target': 'receipt'})


PRINT_JOB_TTL = timedelta(seconds=5)


def _expire_stale_print_jobs(now=None):
    """5 soniyadan oshgan pending/printing joblarni bekor qilish — eski navbat keyin chiqmasin."""
    now = now or timezone.now()
    cutoff = now - PRINT_JOB_TTL
    LabelPrintJob.objects.filter(
        status__in=('pending', 'printing'),
        created_at__lt=cutoff,
    ).update(
        status='failed',
        finished_at=now,
        error_message="Muddati o'tdi (5 soniya) — bekor qilindi",
    )


@csrf_exempt
@require_GET
def print_agent_next(request):
    """PC agent: navbatdagi keyingi pechatni olish (faqat 5 soniyadan yangilari)"""
    auth_err = _agent_auth_response(request)
    if auth_err:
        return auth_err

    now = timezone.now()
    _expire_stale_print_jobs(now)

    job = (
        LabelPrintJob.objects
        .filter(status='pending', created_at__gte=now - PRINT_JOB_TTL)
        .order_by('created_at')
        .first()
    )
    if not job:
        return JsonResponse({'ok': True, 'job': None})

    job.status = 'printing'
    job.started_at = now
    job.save(update_fields=['status', 'started_at'])
    return JsonResponse({'ok': True, 'job': _serialize_print_job(job)})


@csrf_exempt
@require_POST
def print_agent_done(request, pk):
    auth_err = _agent_auth_response(request)
    if auth_err:
        return auth_err
    job = get_object_or_404(LabelPrintJob, pk=pk)
    job.status = 'done'
    job.finished_at = timezone.now()
    job.error_message = ''
    job.save(update_fields=['status', 'finished_at', 'error_message'])
    return JsonResponse({'ok': True})


@csrf_exempt
@require_POST
def print_agent_fail(request, pk):
    auth_err = _agent_auth_response(request)
    if auth_err:
        return auth_err
    job = get_object_or_404(LabelPrintJob, pk=pk)
    err = (request.POST.get('error') or request.GET.get('error') or '').strip()[:1000]
    job.status = 'failed'
    job.finished_at = timezone.now()
    job.error_message = err or 'Unknown error'
    job.save(update_fields=['status', 'finished_at', 'error_message'])
    return JsonResponse({'ok': True})


def vizitka_choice(request):
    """Vizitka yoki carta nomerini chop etish tanlovi"""
    return render(request, 'repairs/vizitka_choice.html')


def vizitka_print(request):
    """Vizitka - Mirkomil +998903283313, POS-58 uchun"""
    return render(request, 'repairs/vizitka_print.html')


def carta_nomer_print(request):
    """Karta raqami - POS-58 uchun"""
    return render(request, 'repairs/carta_nomer_print.html')


def order_edit(request, pk):
    """Buyurtmani tahrirlash"""
    order = get_object_or_404(RepairOrder, shop=request.shop, pk=pk)
    if request.method == 'POST':
        form = RepairOrderForm(request.POST, instance=order)
        if form.is_valid():
            order = form.save(commit=False)
            if order.zapchast_olib_kelish_kerak:
                order.required_parts = _required_parts_with_screen_type(order)
            order.save()
            if order.zapchast_olib_kelish_kerak and order.required_parts:
                order.zapchast_items.all().delete()
                ZapchastItem.objects.create(shop=request.shop, name=order.required_parts, quantity=1, phone_model=order.phone_model, repair_order=order)
            else:
                order.zapchast_items.all().delete()
            messages.success(request, 'Buyurtma yangilandi!')
            return redirect('repairs:order_detail', pk=order.pk)
        else:
            messages.error(request, 'Xatolik! Ma\'lumotlarni tekshiring.')
    else:
        form = RepairOrderForm(instance=order)
    
    return render(request, 'repairs/order_form.html', {'form': form, 'order': order, 'title': 'Buyurtmani tahrirlash'})


def zapchast_zakaz_list(request):
    """Zapchast zakaz ro'yxati - olinmaganlar yuqorida, olindi (chiziqli) pastda.
    Tugatish bosilganda olindilar istoriyaga yuboriladi."""
    q = (request.GET.get('q') or '').strip()
    items = ZapchastItem.objects.filter(shop=request.shop, archived=False)
    if q:
        items = items.filter(
            Q(phone_model__icontains=q) |
            Q(name__icontains=q) |
            Q(repair_order__phone_model__icontains=q)
        )
    items = items.order_by('is_done', '-done_at', '-created_at')
    paginator = Paginator(items, PER_PAGE)
    page_obj = paginator.get_page(request.GET.get('page', 1))
    page_items = page_obj.object_list
    not_done_items = [i for i in page_items if not i.is_done]
    done_items = [i for i in page_items if i.is_done]
    return render(request, 'repairs/zapchast_zakaz_list.html', {
        'items': page_items,
        'not_done_items': not_done_items,
        'done_items': done_items,
        'has_done': bool(done_items),
        'page_obj': page_obj,
        'q': q,
    })


def zapchast_mark_done(request):
    """Tanlangan zapchastlarni olindi qilish - ro'yxat pastiga chiziq bilan ko'chadi"""
    if request.method == 'POST':
        ids = request.POST.get('ids', '')
        if ids:
            try:
                pk_list = [int(x.strip()) for x in ids.split(',') if x.strip()]
                now = timezone.now()
                ZapchastItem.objects.filter(shop=request.shop, pk__in=pk_list, archived=False).update(is_done=True, done_at=now)
                messages.success(request, 'Tanlanganlar olindi belgilandi! Tugatish bosib istoriyaga yuboring.')
            except (ValueError, TypeError):
                pass
    return redirect('repairs:zapchast_zakaz_list')


def zapchast_tugatish(request):
    """Olindi belgilangan zapchastlarni istoriyaga yuborish.
    ids berilsa faqat shularni, aks holda barcha olindilarni yuboradi."""
    if request.method == 'POST':
        ids = request.POST.get('ids', '').strip()
        if ids:
            try:
                pk_list = [int(x.strip()) for x in ids.split(',') if x.strip()]
                count = ZapchastItem.objects.filter(shop=request.shop, pk__in=pk_list, archived=False, is_done=True).update(archived=True)
            except (ValueError, TypeError):
                count = 0
        else:
            count = ZapchastItem.objects.filter(shop=request.shop, archived=False, is_done=True).update(archived=True)
        if count:
            messages.success(request, f'{count} ta zapchast istoriyaga yuborildi!')
        else:
            messages.info(request, 'Istoriyaga yuboriladigan zapchast yo\'q.')
    return redirect('repairs:zapchast_zakaz_list')


def zapchast_toggle(request, pk):
    """Zapchast checkbox toggle - olindi/bekor (faqat ro'yxatdagi archived=False)"""
    item = get_object_or_404(ZapchastItem, shop=request.shop, pk=pk, archived=False)
    item.is_done = not item.is_done
    item.done_at = timezone.now() if item.is_done else None
    item.save()
    return redirect('repairs:zapchast_zakaz_list')


def zapchast_add(request):
    """Zapchast qo'shish - faqat telefon modeli bilan ham qo'shish mumkin"""
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        phone_model = request.POST.get('phone_model', '').strip()
        try:
            quantity = max(1, int(request.POST.get('quantity', 1)))
        except (ValueError, TypeError):
            quantity = 1
        if phone_model or name:
            display_name = name if name else (phone_model or '—')
            ZapchastItem.objects.create(shop=request.shop, name=display_name, phone_model=phone_model or '', quantity=quantity)
            messages.success(request, 'Zapchast qo\'shildi!')
        return redirect('repairs:zapchast_zakaz_list')
    return redirect('repairs:zapchast_zakaz_list')


def zapchast_edit(request, pk):
    """Zapchast tahrirlash"""
    item = get_object_or_404(ZapchastItem, shop=request.shop, pk=pk)
    if request.method == 'POST':
        name = request.POST.get('name', '').strip()
        phone_model = request.POST.get('phone_model', '').strip()
        try:
            quantity = max(1, int(request.POST.get('quantity', 1)))
        except (ValueError, TypeError):
            quantity = 1
        if phone_model or name:
            item.name = name if name else (phone_model or '—')
            item.phone_model = phone_model or ''
            item.quantity = quantity
            item.save()
            messages.success(request, 'Zapchast yangilandi!')
        return redirect('repairs:zapchast_zakaz_list')
    return render(request, 'repairs/zapchast_edit.html', {'item': item})


def zapchast_print(request):
    """Zapchast ro'yxatini POS58 printer uchun pechat - tanlanganlarni chiqaradi"""
    ids = request.GET.get('ids', '')
    if ids:
        try:
            pk_list = [int(x.strip()) for x in ids.split(',') if x.strip()]
            items = ZapchastItem.objects.filter(shop=request.shop, pk__in=pk_list, archived=False)
        except (ValueError, TypeError):
            items = ZapchastItem.objects.none()
    else:
        items = ZapchastItem.objects.none()
    return render(request, 'repairs/zapchast_print.html', {'items': items})


def zapchast_image(request):
    """Zapchast ro'yxatini katta jadvalda - screenshot yoki rasm saqlash uchun"""
    ids = request.GET.get('ids', '')
    if ids:
        try:
            pk_list = [int(x.strip()) for x in ids.split(',') if x.strip()]
            items = ZapchastItem.objects.filter(shop=request.shop, pk__in=pk_list, archived=False)
        except (ValueError, TypeError):
            items = ZapchastItem.objects.none()
    else:
        items = ZapchastItem.objects.none()
    return render(request, 'repairs/zapchast_image.html', {'items': items})


def zapchast_delete(request, pk):
    """Zapchast o'chirish"""
    item = get_object_or_404(ZapchastItem, shop=request.shop, pk=pk)
    if request.method == 'POST':
        item.delete()
        messages.success(request, 'Zapchast o\'chirildi!')
        return redirect('repairs:zapchast_zakaz_list')
    return render(request, 'repairs/zapchast_confirm_delete.html', {'item': item})


def order_delete(request, pk):
    """Buyurtmani o'chirish"""
    order = get_object_or_404(RepairOrder, shop=request.shop, pk=pk)
    next_url = request.GET.get('next') or request.POST.get('next', 'repairs:order_list')
    if request.method == 'POST':
        order.delete()
        messages.success(request, 'Buyurtma o\'chirildi!')
        return redirect(next_url)
    return render(request, 'repairs/order_confirm_delete.html', {'order': order, 'next_url': next_url})


def hide_view(request):
    """Hide view"""
    return render(request, 'repairs/hide.html')


_WEEKDAYS_UZ = (
    'Dushanba', 'Seshanba', 'Chorshanba', 'Payshanba', 'Juma', 'Shanba', 'Yakshanba',
)


def _parse_iso_date(raw):
    raw = (raw or '').strip()
    if not raw:
        return None
    try:
        return datetime.strptime(raw, '%Y-%m-%d').date()
    except ValueError:
        return None


def _done_work_totals():
    qs = DoneWork.objects.all()
    today = timezone.localdate()
    today_qs = qs.filter(created_at__date=today)
    return {
        'today_count': today_qs.count(),
        'today_sum': today_qs.aggregate(s=Sum('price'))['s'] or 0,
        'all_count': qs.count(),
        'all_sum': qs.aggregate(s=Sum('price'))['s'] or 0,
    }


def done_work_list(request):
    q = (request.GET.get('q') or '').strip()
    day = _parse_iso_date(request.GET.get('day'))
    date_from = _parse_iso_date(request.GET.get('from'))
    date_to = _parse_iso_date(request.GET.get('to'))
    # Bitta sana tanlansa, oraliq hisobga olinmaydi.
    if day:
        date_from = None
        date_to = None
    elif date_from and date_to and date_from > date_to:
        date_from, date_to = date_to, date_from

    base = DoneWork.objects.all()
    if q:
        base = base.filter(
            Q(phone_model__icontains=q) | Q(work_done__icontains=q) | Q(raw_text__icontains=q)
        )
    if day:
        base = base.filter(created_at__date=day)
    else:
        if date_from:
            base = base.filter(created_at__date__gte=date_from)
        if date_to:
            base = base.filter(created_at__date__lte=date_to)

    rows = list(base)
    groups = []
    filtered_sum = 0
    for item in rows:
        local_day = timezone.localtime(item.created_at).date()
        if not groups or groups[-1]['date'] != local_day:
            groups.append({
                'date': local_day,
                'weekday': _WEEKDAYS_UZ[local_day.weekday()],
                'items': [],
            })
        groups[-1]['items'].append(item)
        if item.price:
            filtered_sum += item.price

    today = timezone.localdate()
    today_groups = [g for g in groups if g['date'] == today]
    other_groups = [g for g in groups if g['date'] != today]
    date_filter = bool(day or date_from or date_to)

    def _section(key, title, icon, grouped, empty):
        money = 0
        count = 0
        for group in grouped:
            count += len(group['items'])
            for item in group['items']:
                if item.price:
                    money += item.price
        return {
            'key': key,
            'title': title,
            'icon': icon,
            'groups': grouped,
            'count': count,
            'money': money,
            'empty': empty,
        }

    sections = []
    if not date_filter or today_groups:
        sections.append(_section(
            'today', 'Bugungi ishlar', 'bi-sun', today_groups, 'Bugun hali ish kiritilmagan',
        ))
    if not date_filter or other_groups:
        sections.append(_section(
            'all', 'Barcha ishlar', 'bi-list-check', other_groups, 'Boshqa kunlarda ish yo\'q',
        ))

    return render(request, 'repairs/done_work_list.html', {
        'sections': sections,
        'q': q,
        'day': day.isoformat() if day else '',
        'date_from': date_from.isoformat() if date_from else '',
        'date_to': date_to.isoformat() if date_to else '',
        'filtered_count': len(rows),
        'filtered_sum': filtered_sum,
        'has_filter': bool(q or day or date_from or date_to),
        'date_filter': date_filter,
        **_done_work_totals(),
    })


def done_work_create(request):
    if request.method == 'POST':
        form = DoneWorkForm(request.POST)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.shop = request.shop
            obj.source = 'manual'
            obj.save()
            messages.success(request, 'Ish saqlandi.')
            return redirect('repairs:done_work_list')
    else:
        form = DoneWorkForm()
    return render(request, 'repairs/done_work_form.html', {'form': form, 'title': 'Ish kiritish'})


def done_work_edit(request, pk):
    obj = get_object_or_404(DoneWork, pk=pk)
    if request.method == 'POST':
        form = DoneWorkForm(request.POST, instance=obj)
        if form.is_valid():
            form.save()
            messages.success(request, 'Ish yangilandi.')
            return redirect('repairs:done_work_list')
    else:
        form = DoneWorkForm(instance=obj)
    return render(request, 'repairs/done_work_form.html', {'form': form, 'title': 'Ishni tahrirlash', 'obj': obj})


def done_work_delete(request, pk):
    obj = get_object_or_404(DoneWork, pk=pk)
    if request.method == 'POST':
        obj.delete()
        messages.success(request, "Ish o'chirildi.")
        return redirect('repairs:done_work_list')
    return render(request, 'repairs/done_work_confirm_delete.html', {'obj': obj})