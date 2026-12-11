from collections import defaultdict
from datetime import timedelta
from itertools import groupby
import json

from django.views.generic import TemplateView, ListView, DetailView
from django.shortcuts import render, redirect, get_object_or_404
from django.http import JsonResponse
from django.db.models import Avg, Count, Q, Sum, Value
from django.db.models.functions import Coalesce, TruncMonth
from django.core.paginator import Paginator
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.utils.decorators import method_decorator
from django.utils.timezone import now as timezone_now


class StudentLoginRequiredMixin:
    """Custom mixin - request.student borligini tekshirish"""
    
    def dispatch(self, request, *args, **kwargs):
        if not hasattr(request, 'student') or not request.student:
            messages.warning(request, "Iltimos, tizimga kiring")
            return redirect('login')
        return super().dispatch(request, *args, **kwargs)


class HomeView(TemplateView):
    """Asosiy sahifa - Login qilmagan foydalanuvchilar uchun"""
    template_name = 'home.html'
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['page_title'] = "Psixologik Test Tizimi"
        
        # Testlar statistikasi (umumiy)
        from main.models import Quiz
        context['total_quizzes'] = Quiz.objects.filter(is_active=True).count()
        context['psychological_tests'] = Quiz.objects.filter(
            is_active=True,
            quiz_type='psychological'
        ).count()
        context['standard_tests'] = Quiz.objects.filter(
            is_active=True,
            quiz_type='standard'
        ).count()
        
        return context


class StudentDashboardView(StudentLoginRequiredMixin, TemplateView):
    """Student dashboard - Asosiy sahifa"""
    template_name = 'dashboard.html'
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        student = self.request.student

        # Cron kechiksa ham dashboardda muddati o'tgan test ko'rinib qolmasin.
        from main.services import expire_overdue_attempts
        expire_overdue_attempts(student=student)
        
        from main.models import Quiz, QuizAttempt, Result, PsychologicalResult
        
        # Student ma'lumotlari
        context['student'] = student
        
        # Mavjud testlar (faol)
        available_quizzes = Quiz.objects.filter(is_active=True).order_by('-created_at')[:6]
        context['available_quizzes'] = available_quizzes
        context['total_quizzes'] = Quiz.objects.filter(is_active=True).count()
        
        # Student urinishlari
        attempts = QuizAttempt.objects.filter(student=student)
        context['total_attempts'] = attempts.count()
        context['completed_attempts'] = attempts.filter(status='completed').count()
        
        # Joriy test (in_progress)
        in_progress = QuizAttempt.objects.filter(
            student=student,
            status='in_progress'
        ).select_related('quiz').first()
        context['current_attempt'] = in_progress
        
        # Standart testlar natijalari
        standard_results = Result.objects.filter(attempt__student=student)
        context['standard_results_count'] = standard_results.count()
        context['standard_passed_count'] = standard_results.filter(passed=True).count()
        context['standard_failed_count'] = standard_results.filter(passed=False).count()
        
        # Psixologik testlar natijalari
        psychological_results = PsychologicalResult.objects.filter(attempt__student=student)
        context['psychological_results_count'] = psychological_results.count()
        
        # O'rtacha ball (faqat standart testlar uchun)
        if standard_results.exists():
            avg_percentage = standard_results.aggregate(Avg('percentage'))['percentage__avg']
            context['average_percentage'] = round(avg_percentage, 2)
        else:
            context['average_percentage'] = 0
        
        # Oxirgi natijalar (aralash)
        recent_standard = list(standard_results.select_related(
            'attempt__quiz'
        ).order_by('-created_at')[:3])
        
        recent_psychological = list(psychological_results.select_related(
            'attempt__quiz'
        ).order_by('-created_at')[:2])
        
        # Aralashtirib, vaqt bo'yicha saralash
        all_recent = recent_standard + recent_psychological
        all_recent.sort(key=lambda x: x.created_at, reverse=True)
        context['recent_results'] = all_recent[:5]
        
        return context


class StudentProfileView(StudentLoginRequiredMixin, TemplateView):
    """Student profil sahifasi"""
    template_name = 'profile.html'
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        student = self.request.student
        
        context['student'] = student
        
        # Qo'shimcha ma'lumotlar (agar qiz talaba bo'lsa)
        if hasattr(student, 'girl_details'):
            context['girl_details'] = student.girl_details
        
        # Guruhlar
        if student.group:
            context['group'] = student.group
        
        # Login tarixi
        from UserSession.models import LoginHistory
        context['login_history'] = LoginHistory.objects.filter(
            student=student
        ).order_by('-login_time')[:10]
        
        # Faol sessionlar
        from UserSession.models import UserSession
        context['active_sessions'] = UserSession.objects.filter(
            student=student,
            is_active=True
        ).order_by('-last_activity')
        
        # Test statistikasi
        from main.models import QuizAttempt
        total_attempts = QuizAttempt.objects.filter(student=student).count()
        completed = QuizAttempt.objects.filter(
            student=student,
            status='completed'
        ).count()
        
        context['total_attempts'] = total_attempts
        context['completed_attempts'] = completed
        
        return context


class QuizListView(StudentLoginRequiredMixin, ListView):
    """Barcha testlar ro'yxati"""
    template_name = 'quiz_list.html'
    context_object_name = 'quizzes'
    paginate_by = 12
    
    def get_queryset(self):
        from main.models import Quiz
        return Quiz.objects.filter(is_active=True).order_by('-created_at')
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        student = self.request.student

        from main.services import expire_overdue_attempts
        expire_overdue_attempts(student=student)
        
        # Har bir test uchun student urinishini qo'shish
        from main.models import QuizAttempt
        quizzes = context['quizzes']
        
        for quiz in quizzes:
            quiz.student_attempt = QuizAttempt.objects.filter(
                student=student,
                quiz=quiz
            ).order_by('-started_at').first()
        
        return context


class QuizDetailView(StudentLoginRequiredMixin, DetailView):
    """Test tafsilotlari"""
    template_name = 'quiz_detail.html'
    context_object_name = 'quiz'
    
    def get_object(self):
        from main.models import Quiz
        return get_object_or_404(Quiz, pk=self.kwargs['pk'], is_active=True)
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        student = self.request.student
        quiz = self.object

        from main.services import expire_overdue_attempts
        expire_overdue_attempts(student=student)
        
        from main.models import QuizAttempt, Result, PsychologicalResult
        
        # Student urinishlari
        attempts = QuizAttempt.objects.filter(
            student=student,
            quiz=quiz
        ).order_by('-started_at')
        
        context['attempts'] = attempts
        context['total_attempts'] = attempts.count()
        
        # Faol urinish
        current_attempt = attempts.filter(status='in_progress').first()
        context['current_attempt'] = current_attempt
        
        # Eng yaxshi natija
        best_result = None
        if quiz.is_standard():
            # Standart test
            if attempts.filter(status='completed').exists():
                best_result = Result.objects.filter(
                    attempt__in=attempts
                ).order_by('-percentage').first()
        else:
            # Psixologik test - so'nggi natija
            if attempts.filter(status='completed').exists():
                best_result = PsychologicalResult.objects.filter(
                    attempt__in=attempts
                ).order_by('-created_at').first()
        
        context['best_result'] = best_result
        context['is_psychological'] = quiz.is_psychological()
        
        # Urinish imkoni borligini tekshirish
        if quiz.is_standard():
            context['can_attempt'] = quiz.can_attempt(student)
        else:
            context['can_attempt'] = True  # Psixologik testlar uchun cheklov yo'q
        
        return context


class QuizTakeView(StudentLoginRequiredMixin, TemplateView):
    """Test topshirish"""
    template_name = 'take_quiz.html'
    
    def get(self, request, pk):
        from main.models import Quiz, QuizAttempt
        
        student = request.student
        quiz = get_object_or_404(Quiz, pk=pk, is_active=True)
        
        # Faol urinish borligini tekshirish
        attempt = QuizAttempt.objects.filter(
            student=student,
            quiz=quiz,
            status='in_progress'
        ).first()
        
        if not attempt:
            if not quiz.can_attempt(student):
                messages.error(
                    request,
                    f"Siz bu testga maksimal urinishlar soniga ({quiz.attempt_limit}) yetdingiz. "
                    f"Boshqa urinish qila olmaysiz."
                )
                return redirect('quiz_detail', pk=quiz.pk)
            
            attempt = QuizAttempt.objects.create(
                student=student,
                quiz=quiz
            )
            messages.success(request, f"Test boshlandi: {quiz.title}")
        
        if attempt.is_time_expired():
            attempt.expire_attempt()
            messages.warning(request, "Vaqt tugadi! Test avtomatik yakunlandi.")
            return redirect('quiz_result', attempt_id=attempt.id)
        
        questions = quiz.questions.prefetch_related('options').order_by('order')
        
        from main.models import UserResponse
        responses = {
            r.question_id: r.selected_option_id
            for r in UserResponse.objects.filter(attempt=attempt)
        }
        
        remaining_time = attempt.get_remaining_time()
        context = {
            'quiz': quiz,
            'attempt': attempt,
            'questions': questions,
            'responses': responses,
            'remaining_time': remaining_time,
            'remaining_time_display': (
                f'{remaining_time // 60:02d}:{remaining_time % 60:02d}'
            ),
            'expires_at_iso': attempt.get_expiration_time().isoformat(),
            'total_questions': questions.count(),
            'answered_count': len(responses),
            'is_psychological': quiz.is_psychological(),
        }
        
        return render(request, self.template_name, context)
    
    def post(self, request, pk):
        """Javoblarni saqlash"""
        from main.models import Quiz, QuizAttempt, Question, Option, UserResponse
        
        student = request.student
        quiz = get_object_or_404(Quiz, pk=pk)
        
        # Faol urinishni topish
        attempt = QuizAttempt.objects.filter(
            student=student,
            quiz=quiz,
            status='in_progress'
        ).first()
        
        if not attempt:
            return JsonResponse({
                'error': 'Urinish topilmadi'
            }, status=404)
        
        # Vaqt tugaganligini tekshirish
        if attempt.is_time_expired():
            attempt.expire_attempt()
            return JsonResponse({
                'error': 'Vaqt tugadi',
                'redirect': f'/quiz/{attempt.id}/result/'
            }, status=400)
        
        # Javoblarni saqlash
        action = request.POST.get('action', 'save')
        saved_count = 0
        
        for key, value in request.POST.items():
            if key.startswith('question_'):
                question_id = key.split('_')[1]
                option_id = value
                
                if not option_id:
                    continue
                
                try:
                    question = Question.objects.get(id=question_id, quiz=quiz)
                    option = Option.objects.get(id=option_id, question=question)
                    
                    UserResponse.objects.update_or_create(
                        attempt=attempt,
                        question=question,
                        defaults={'selected_option': option}
                    )
                    saved_count += 1
                    
                except (Question.DoesNotExist, Option.DoesNotExist):
                    continue
        
        # Agar "Yakunlash" bosilgan bo'lsa
        if action == 'submit':
            attempt.complete_attempt()
            messages.success(request, "Test muvaffaqiyatli yakunlandi!")
            return redirect('quiz_result', attempt_id=attempt.id)
        
        # Agar "Saqlash" bosilgan bo'lsa
        return JsonResponse({
            'success': True,
            'message': f'{saved_count} ta javob saqlandi',
            'saved_count': saved_count
        })


class QuizResultView(StudentLoginRequiredMixin, DetailView):
    """Test natijasi - Standart va Psixologik"""
    template_name = 'result.html'
    context_object_name = 'attempt'
    
    def get_object(self):
        from main.models import QuizAttempt
        attempt_id = self.kwargs['attempt_id']
        return get_object_or_404(
            QuizAttempt.objects.select_related('quiz', 'student'),
            id=attempt_id,
            student=self.request.student
        )
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        attempt = self.object
        quiz = attempt.quiz
        
        from main.models import UserResponse
        
        context['quiz'] = quiz
        context['is_psychological'] = quiz.is_psychological()
        
        if quiz.is_standard():
            context['result'] = attempt.result
            responses = UserResponse.objects.filter(
                attempt=attempt
            ).select_related(
                'question',
                'selected_option'
            ).order_by('question__order')
            
            context['responses'] = responses
            
            correct_count = responses.filter(is_correct=True).count()
            wrong_count = responses.filter(
                is_correct=False,
                selected_option__isnull=False
            ).count()
            total_questions = quiz.get_total_questions()
            unanswered = total_questions - responses.count()
            
            context['correct_count'] = correct_count
            context['wrong_count'] = wrong_count
            context['unanswered_count'] = unanswered
            context['total_questions'] = total_questions
            
        else:
            from main.models import PsychologicalScaleResult
            
            psychological_result = attempt.psychological_result
            context['psychological_result'] = psychological_result
            
            scale_results = PsychologicalScaleResult.objects.filter(
                result=psychological_result
            ).select_related('scale', 'category')
            
            context['scale_results'] = scale_results
            
            responses = UserResponse.objects.filter(
                attempt=attempt
            ).select_related(
                'question',
                'question__psychological_scale',
                'selected_option'
            ).order_by('question__order')
            
            context['responses'] = responses
            
            total_questions = quiz.get_total_questions()
            answered = responses.count()
            unanswered = total_questions - answered
            
            context['total_questions'] = total_questions
            context['answered_count'] = answered
            context['unanswered_count'] = unanswered
        
        return context


class ResultsHistoryView(StudentLoginRequiredMixin, ListView):
    """Barcha natijalar tarixi"""
    template_name = 'results_history.html'
    context_object_name = 'results'
    paginate_by = 10
    
    def get_queryset(self):
        from main.models import QuizAttempt
        
        return QuizAttempt.objects.filter(
            student=self.request.student,
            status='completed'
        ).select_related('quiz').order_by('-completed_at')
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        
        from main.models import Result, PsychologicalResult
        
        standard_results = Result.objects.filter(
            attempt__student=self.request.student
        )
        
        if standard_results.exists():
            context['total_standard_tests'] = standard_results.count()
            context['passed_tests'] = standard_results.filter(passed=True).count()
            context['failed_tests'] = standard_results.filter(passed=False).count()
            context['average_score'] = round(
                standard_results.aggregate(Avg('percentage'))['percentage__avg'],
                2
            )
        else:
            context['total_standard_tests'] = 0
            context['passed_tests'] = 0
            context['failed_tests'] = 0
            context['average_score'] = 0
        
        psychological_results = PsychologicalResult.objects.filter(
            attempt__student=self.request.student
        )
        context['total_psychological_tests'] = psychological_results.count()
        
        return context


class StudentStatisticsView(StudentLoginRequiredMixin, TemplateView):
    """Student statistikasi - Standart testlar uchun"""
    template_name = 'statistics.html'
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        student = self.request.student
        
        from main.models import Result
        
        results = Result.objects.filter(
            attempt__student=student
        ).select_related('attempt__quiz').order_by('created_at')
        
        chart_data = {
            'labels': [],
            'scores': [],
            'passed': []
        }
        
        for result in results:
            quiz_title = result.attempt.quiz.title
            short_title = (quiz_title[:20] + '...') if len(quiz_title) > 20 else quiz_title
            
            chart_data['labels'].append(short_title)
            chart_data['scores'].append(float(result.percentage))
            chart_data['passed'].append(1 if result.passed else 0)
        
        context['chart_data'] = json.dumps(chart_data)
        
        context['total_tests'] = results.count()
        context['passed_tests'] = results.filter(passed=True).count()
        context['failed_tests'] = results.filter(passed=False).count()
        
        if results.exists():
            context['average_score'] = round(
                results.aggregate(Avg('percentage'))['percentage__avg'],
                2
            )
            context['highest_score'] = results.order_by('-percentage').first()
            context['lowest_score'] = results.order_by('percentage').first()
        else:
            context['average_score'] = 0
            context['highest_score'] = None
            context['lowest_score'] = None
        
        from main.models import PsychologicalResult
        context['psychological_tests_count'] = PsychologicalResult.objects.filter(
            attempt__student=student
        ).count()
        
        return context


class PsychologicalTestsView(StudentLoginRequiredMixin, ListView):
    """Faqat psixologik testlar"""
    template_name = 'psychological_tests.html'
    context_object_name = 'quizzes'
    paginate_by = 12
    
    def get_queryset(self):
        from main.models import Quiz
        return Quiz.objects.filter(
            is_active=True,
            quiz_type='psychological'
        ).order_by('-created_at')
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        student = self.request.student

        from main.services import expire_overdue_attempts
        expire_overdue_attempts(student=student)
        
        # Har bir test uchun student urinishini qo'shish
        from main.models import QuizAttempt
        quizzes = context['quizzes']
        
        for quiz in quizzes:
            quiz.student_attempt = QuizAttempt.objects.filter(
                student=student,
                quiz=quiz
            ).order_by('-started_at').first()
        
        return context


class PsychologicalResultsView(StudentLoginRequiredMixin, ListView):
    """Psixologik testlar natijalari"""
    template_name = 'psychological_results.html'
    context_object_name = 'results'
    paginate_by = 10
    
    def get_queryset(self):
        from main.models import PsychologicalResult
        
        return PsychologicalResult.objects.filter(
            attempt__student=self.request.student
        ).select_related('attempt__quiz').order_by('-created_at')
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        
        # Har bir natija uchun shkalalarni qo'shish
        from main.models import PsychologicalScaleResult
        
        for result in context['results']:
            result.scale_results_list = PsychologicalScaleResult.objects.filter(
                result=result
            ).select_related('scale', 'category')
        
        return context


# =========================================================
#  ADMIN: Psixologik natijalar statistikasi (grafiklar)
# =========================================================

@method_decorator(staff_member_required, name='dispatch')
class AdminPsychologicalStatisticsView(TemplateView):
    """
    Admin panel uchun psixologik natijalar statistikasi
    - Rang taqsimoti donut chart
    - Vaqt bo'yicha stacked bar
    - Shkalalar bo'yicha horizontal bar
    - Fakultet va guruh bo'yicha grafiklar
    """
    template_name = 'admin_psychological_stats.html'

    # ─── Rang ikonlari ───
    COLOR_ICONS = {
        'green': '🟢',
        'yellow': '🟡',
        'orange': '🟠',
        'red': '🔴',
    }
    COLOR_LABELS = {
        'green': 'Yashil',
        'yellow': 'Sariq',
        'orange': "To'q sariq",
        'red': 'Qizil',
    }

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        from django.db.models import Prefetch
        from main.models import PsychologicalResult, PsychologicalScaleResult, Quiz
        from student.models import Student, StudentGroup

        # ── GET params ──
        selected_quiz_id  = self.request.GET.get('quiz', '')
        selected_faculty  = self.request.GET.get('faculty', '')
        selected_level    = self.request.GET.get('level', '')
        selected_group_id = self.request.GET.get('group', '')

        filters = {}
        if selected_quiz_id:
            filters['attempt__quiz_id'] = selected_quiz_id
        if selected_faculty:
            filters['attempt__student__faculty'] = selected_faculty
        if selected_level:
            filters['attempt__student__level'] = selected_level
        if selected_group_id:
            filters['attempt__student__group_id'] = selected_group_id

        results = PsychologicalResult.objects.filter(**filters)
        scale_results = PsychologicalScaleResult.objects.filter(
            **{f'result__{field}': value for field, value in filters.items()}
        )
        categorized_results = scale_results.filter(category__isnull=False)

        # ── Color counts and faculty distribution ──
        color_counts = defaultdict(int)
        faculty_counts = defaultdict(dict)
        for faculty, color, count in (
            categorized_results.values_list('result__attempt__student__faculty', 'category__color')
            .annotate(count=Count('pk'))
        ):
            faculty_counts[faculty][color] = count
            color_counts[color] += count

        total_color = sum(color_counts.values()) or 1

        def pct(val):
            return round(val / total_color * 100, 1)

        # ── Color chart data (donut) ──
        color_chart_data = {
            'labels': list(self.COLOR_LABELS.values()),
            'values': [color_counts[color] for color in self.COLOR_LABELS],
            'percentages': [pct(color_counts[color]) for color in self.COLOR_LABELS],
        }

        # ── Timeline data (last 10 months) ──
        now = timezone_now()
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        months = [month_start]
        for _ in range(9):
            month_start = (month_start - timedelta(days=1)).replace(day=1)
            months.append(month_start)
        months.reverse()

        monthly_counts = {
            (month, color): count
            for month, color, count in (
                categorized_results.filter(result__created_at__gte=months[0], result__created_at__lt=now)
                .annotate(month=TruncMonth('result__created_at', tzinfo=now.tzinfo))
                .values_list('month', 'category__color')
                .annotate(count=Count('pk'))
            )
        }
        timeline_labels = [month.strftime('%b %Y') for month in months]
        timeline_chart_data = {
            'labels': timeline_labels,
            **{
                color: [monthly_counts.get((month, color), 0) for month in months]
                for color in self.COLOR_LABELS
            },
        }

        # ── Scale stats ──
        scale_rows = scale_results.filter(scale__quiz__quiz_type='psychological')
        if selected_quiz_id:
            scale_rows = scale_rows.filter(scale__quiz_id=selected_quiz_id)
        scale_rows = (
            scale_rows.annotate(
                category_name=Coalesce('category__name', Value('Nomalum')),
                category_color=Coalesce('category__color', Value('none')),
            )
            .values('scale_id', 'scale__name', 'category_name', 'category_color')
            .annotate(count=Count('pk'), score_sum=Sum('total_score'))
            .order_by(
                '-scale__quiz__created_at', 'scale__order', 'scale_id',
                '-count', 'category_name', 'category_color',
            )
        )

        scale_stats = []
        for _, rows in groupby(scale_rows, key=lambda row: row['scale_id']):
            categories = list(rows)
            total_sr = sum(row['count'] for row in categories)
            score_sum = sum(row['score_sum'] for row in categories)
            scale_stats.append({
                'scale_name': categories[0]['scale__name'],
                'total_results': total_sr,
                'avg_score': round(score_sum / total_sr, 1),
                'category_stats': [
                    {
                        'category_name': row['category_name'],
                        'color': row['category_color'],
                        'count': row['count'],
                        'pct': round(row['count'] / total_sr * 100, 1),
                    }
                    for row in categories
                ],
            })

        scale_chart_data = {
            'labels': [scale['scale_name'][:25] for scale in scale_stats],
            'avg_scores': [scale['avg_score'] for scale in scale_stats],
        }

        # ── Faculty stats ──
        faculties_list = list(
            Student.objects.values_list('faculty', flat=True)
            .distinct().exclude(faculty__isnull=True).exclude(faculty='')
        )

        # ── Level (kurs) list ──
        levels_list = list(
            Student.objects.values_list('level', flat=True)
            .distinct().exclude(level__isnull=True).exclude(level='')
            .order_by('level')
        )
        chart_faculties = [faculty for faculty in faculties_list if faculty in faculty_counts]
        faculty_chart_data = {
            'labels': [faculty[:15] + '…' if len(faculty) > 15 else faculty for faculty in chart_faculties],
            **{
                color: [faculty_counts[faculty].get(color, 0) for faculty in chart_faculties]
                for color in self.COLOR_LABELS
            },
        }

        # ── Group stats ──
        groups_qs = StudentGroup.objects.all()
        group_counts = dict(
            results.order_by().values_list('attempt__student__group_id').annotate(count=Count('pk'))
        )
        total_results = sum(group_counts.values())
        chart_groups = [group for group in groups_qs if group.pk in group_counts]

        group_chart_data = {
            'labels': [group.group_name[:12] for group in chart_groups],
            'values': [group_counts[group.pk] for group in chart_groups],
        }

        # ── Recent results (last 30) ──
        recent_results = results.select_related(
            'attempt__student__group', 'attempt__quiz',
        ).prefetch_related(
            Prefetch(
                'scale_results',
                queryset=PsychologicalScaleResult.objects.filter(category__isnull=False).select_related('category'),
            )
        )[:30]
        recent_list = []
        for r in recent_results:
            student = r.attempt.student
            grp = student.group

            tags = []
            for sr in r.scale_results.all():
                tags.append({
                    'color': sr.category.color,
                    'icon': self.COLOR_ICONS.get(sr.category.color, '⚪'),
                    'label': sr.category.name,
                })

            recent_list.append({
                'id': r.id,
                'student_name': student.student_name or '-',
                'faculty': student.faculty or '-',
                'group_name': grp.group_name if grp else '-',
                'quiz_title': r.attempt.quiz.title,
                'color_tags': tags[:4],
                'created_at': r.created_at.strftime('%d.%m.%Y %H:%M') if r.created_at else '-',
            })

        # ── Filter selects ──
        context.update({
            # filter options
            'quizzes': Quiz.objects.filter(quiz_type='psychological', is_active=True),
            'faculties': faculties_list,
            'levels': levels_list,
            'groups': groups_qs,
            # selected values
            'selected_quiz_id': selected_quiz_id,
            'selected_faculty': selected_faculty,
            'selected_level': selected_level,
            'selected_group_id': selected_group_id,
            # summary
            'total_results': total_results,
            'color_counts': dict(color_counts),
            'green_pct': pct(color_counts['green']),
            'yellow_pct': pct(color_counts['yellow']),
            'orange_pct': pct(color_counts['orange']),
            'red_pct': pct(color_counts['red']),
            # chart JSON
            'color_chart_data': json.dumps(color_chart_data),
            'timeline_chart_data': json.dumps(timeline_chart_data),
            'scale_chart_data': json.dumps(scale_chart_data),
            'faculty_chart_data': json.dumps(faculty_chart_data),
            'group_chart_data': json.dumps(group_chart_data),
            'timeline_labels': timeline_labels,
            # scale cards
            'scale_stats': scale_stats,
            'faculty_stats': bool(chart_faculties),
            # table
            'recent_results': recent_list,
        })
        return context


@method_decorator(staff_member_required, name='dispatch')
class AdminPsychologicalRiskStudentsView(TemplateView):
    """Admin uchun eng so'nggi natijasida qizil kategoriya chiqqan talabalar.

    Bu birinchi bosqichda faqat kuzatuv ro'yxati. U hali case/task yoki tutor
    workflow yaratmaydi. Talaba faqat eng so'nggi psixologik natijasida kamida
    bitta ``red`` kategoriya bo'lsa ro'yxatga kiritiladi.
    """

    template_name = 'admin_psychological_risk_students.html'
    page_size = 20

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        from django.db.models import Prefetch
        from main.models import PsychologicalResult, PsychologicalScaleResult, Quiz
        from student.models import Student, StudentGroup

        selected_quiz_id = self.request.GET.get('quiz', '')
        selected_faculty = self.request.GET.get('faculty', '')
        selected_level = self.request.GET.get('level', '')
        selected_group_id = self.request.GET.get('group', '')
        search_query = self.request.GET.get('q', '').strip()

        scale_results = PsychologicalScaleResult.objects.select_related(
            'scale', 'category'
        )
        results_qs = PsychologicalResult.objects.select_related(
            'attempt__student__group',
            'attempt__quiz',
        ).prefetch_related(
            Prefetch('scale_results', queryset=scale_results)
        ).order_by('-created_at', '-id')

        if selected_quiz_id:
            results_qs = results_qs.filter(attempt__quiz_id=selected_quiz_id)
        if selected_faculty:
            results_qs = results_qs.filter(attempt__student__faculty=selected_faculty)
        if selected_level:
            results_qs = results_qs.filter(attempt__student__level=selected_level)
        if selected_group_id:
            results_qs = results_qs.filter(attempt__student__group_id=selected_group_id)
        if search_query:
            results_qs = results_qs.filter(
                Q(attempt__student__student_name__icontains=search_query)
                | Q(attempt__student__student_id_number__icontains=search_query)
                | Q(attempt__student__hemis_id__icontains=search_query)
            )

        # Natijalar yangi -> eski keladi. Shuning uchun har bir talabaning
        # birinchi ko'ringan natijasi uning eng so'nggi psixologik natijasidir.
        seen_student_ids = set()
        risk_students = []
        for result in results_qs:
            student = result.attempt.student
            if student.pk in seen_student_ids:
                continue
            seen_student_ids.add(student.pk)

            red_scales = [
                scale_result
                for scale_result in result.scale_results.all()
                if scale_result.category and scale_result.category.color == 'red'
            ]
            if not red_scales:
                continue

            group = student.group
            risk_students.append({
                'student': student,
                'result': result,
                'group_name': group.group_name if group else '-',
                'red_scales': red_scales,
                'red_scale_count': len(red_scales),
            })

        paginator = Paginator(risk_students, self.page_size)
        page_obj = paginator.get_page(self.request.GET.get('page', '1'))
        filter_params = self.request.GET.copy()
        filter_params.pop('page', None)

        context.update({
            'page_obj': page_obj,
            'risk_students': page_obj.object_list,
            'risk_students_count': paginator.count,
            'selected_quiz_id': selected_quiz_id,
            'selected_faculty': selected_faculty,
            'selected_level': selected_level,
            'selected_group_id': selected_group_id,
            'search_query': search_query,
            'filter_query': filter_params.urlencode(),
            'quizzes': Quiz.objects.filter(quiz_type='psychological').order_by('title'),
            'faculties': Student.objects.values_list(
                'faculty', flat=True
            ).distinct().exclude(faculty__isnull=True).exclude(faculty='').order_by('faculty'),
            'levels': Student.objects.values_list(
                'level', flat=True
            ).distinct().exclude(level__isnull=True).exclude(level='').order_by('level'),
            'groups': StudentGroup.objects.all().order_by('group_name'),
        })
        return context


PSYCHOLOGICAL_COLOR_PRIORITY = {
    'red': 0,
    'orange': 1,
    'yellow': 2,
    'green': 3,
}
PSYCHOLOGICAL_COLOR_LABELS = {
    'red': 'Qizil',
    'orange': "To'q sariq",
    'yellow': 'Sariq',
    'green': 'Yashil',
    'none': 'Natija yo‘q',
}


def _psychological_result_summary(result):
    """Template uchun bitta psixologik natijani xavfsiz umumlashtiradi."""
    scale_results = list(result.scale_results.all())
    colored = [
        scale_result.category.color
        for scale_result in scale_results
        if scale_result.category
    ]
    worst_color = min(
        colored,
        key=lambda color: PSYCHOLOGICAL_COLOR_PRIORITY.get(color, 99),
        default='none',
    )
    return {
        'scale_results': scale_results,
        'worst_color': worst_color,
        'worst_label': PSYCHOLOGICAL_COLOR_LABELS.get(worst_color, 'Noma’lum'),
        'red_count': sum(1 for color in colored if color == 'red'),
    }


def _psychological_attempt_result(attempt):
    """Attemptdagi optional OneToOne natijani RelatedObjectDoesNotExist'siz oladi."""
    from main.models import PsychologicalResult

    try:
        return attempt.psychological_result
    except PsychologicalResult.DoesNotExist:
        return None


@method_decorator(staff_member_required, name='dispatch')
class AdminPsychologicalPassportsView(TemplateView):
    """Barcha talabalar uchun psixologik passportlar ro'yxati."""

    template_name = 'admin_psychological_passports.html'
    page_size = 20

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        from django.db.models import Prefetch, prefetch_related_objects
        from main.models import PsychologicalResult, PsychologicalScaleResult, QuizAttempt
        from student.models import Student, StudentGroup

        search_query = self.request.GET.get('q', '').strip()
        selected_faculty = self.request.GET.get('faculty', '')
        selected_level = self.request.GET.get('level', '')
        selected_group_id = self.request.GET.get('group', '')

        students_qs = Student.objects.select_related('group').order_by('student_name', 'student_id_number')
        if search_query:
            students_qs = students_qs.filter(
                Q(student_name__icontains=search_query)
                | Q(student_id_number__icontains=search_query)
                | Q(hemis_id__icontains=search_query)
            )
        if selected_faculty:
            students_qs = students_qs.filter(faculty=selected_faculty)
        if selected_level:
            students_qs = students_qs.filter(level=selected_level)
        if selected_group_id:
            students_qs = students_qs.filter(group_id=selected_group_id)

        paginator = Paginator(students_qs, self.page_size)
        page_obj = paginator.get_page(self.request.GET.get('page', '1'))
        page_students = list(page_obj.object_list)

        scale_results = PsychologicalScaleResult.objects.select_related('scale', 'category')
        psych_attempts = QuizAttempt.objects.filter(
            quiz__quiz_type='psychological',
            status__in=('completed', 'expired'),
        ).select_related('quiz', 'psychological_result').prefetch_related(
            Prefetch('psychological_result__scale_results', queryset=scale_results)
        ).order_by('-started_at', '-id')
        prefetch_related_objects(
            page_students,
            Prefetch('quiz_attempts', queryset=psych_attempts, to_attr='psychological_attempts'),
        )

        tested_on_page = 0
        for student in page_students:
            results = [
                result for attempt in getattr(student, 'psychological_attempts', [])
                for result in [_psychological_attempt_result(attempt)]
                if result is not None
            ]
            results.sort(key=lambda result: (result.created_at, result.id), reverse=True)
            latest_result = results[0] if results else None
            summary = _psychological_result_summary(latest_result) if latest_result else {
                'scale_results': [],
                'worst_color': 'none',
                'worst_label': PSYCHOLOGICAL_COLOR_LABELS['none'],
                'red_count': 0,
            }
            if latest_result:
                tested_on_page += 1
                summary['latest_result'] = latest_result
            else:
                summary['latest_result'] = None
            summary['test_count'] = len(results)
            student.passport_summary = summary

        filter_params = self.request.GET.copy()
        filter_params.pop('page', None)
        context.update({
            'page_obj': page_obj,
            'students': page_students,
            'total_students': paginator.count,
            'tested_on_page': tested_on_page,
            'search_query': search_query,
            'selected_faculty': selected_faculty,
            'selected_level': selected_level,
            'selected_group_id': selected_group_id,
            'filter_query': filter_params.urlencode(),
            'faculties': Student.objects.values_list('faculty', flat=True).distinct().exclude(
                faculty__isnull=True
            ).exclude(faculty='').order_by('faculty'),
            'levels': Student.objects.values_list('level', flat=True).distinct().exclude(
                level__isnull=True
            ).exclude(level='').order_by('level'),
            'groups': StudentGroup.objects.all().order_by('group_name'),
        })
        return context


@method_decorator(staff_member_required, name='dispatch')
class AdminPsychologicalPassportDetailView(TemplateView):
    """Bitta talabaning barcha psixologik natijalari asosidagi passporti."""

    template_name = 'admin_psychological_passport_detail.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        from django.db.models import Prefetch
        from main.models import PsychologicalResult, PsychologicalScaleResult
        from student.models import Student

        student = get_object_or_404(
            Student.objects.select_related('group'),
            pk=self.kwargs['student_id'],
        )
        results = list(
            PsychologicalResult.objects.filter(
                attempt__student=student,
                attempt__quiz__quiz_type='psychological',
            ).select_related(
                'attempt__quiz',
            ).prefetch_related(
                Prefetch(
                    'scale_results',
                    queryset=PsychologicalScaleResult.objects.select_related('scale', 'category'),
                )
            ).order_by('-created_at', '-id')
        )

        for result in results:
            result.passport_summary = _psychological_result_summary(result)

        latest_result = results[0] if results else None
        latest_summary = _psychological_result_summary(latest_result) if latest_result else {
            'scale_results': [],
            'worst_color': 'none',
            'worst_label': PSYCHOLOGICAL_COLOR_LABELS['none'],
            'red_count': 0,
        }
        context.update({
            'student': student,
            'results': results,
            'latest_result': latest_result,
            'latest_summary': latest_summary,
            'total_results': len(results),
        })
        return context
