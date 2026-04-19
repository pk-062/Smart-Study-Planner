import os
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, abort
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, login_user, logout_user, login_required, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from datetime import datetime, date, timedelta
from models import db, User, Subject, Topic, ScheduleItem, Goal, Note, ChatMessage
from scheduler_logic import generate_schedule, get_ai_recommendations, get_slot_recommendation, fill_next_available_slot
from google import genai
from dotenv import load_dotenv

load_dotenv() # Load variables from .env

app = Flask(__name__)
app.config['SECRET_KEY'] = 'dev-secret-key-12345'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///study_planner.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db.init_app(app)
login_manager = LoginManager()
login_manager.login_view = 'login'
login_manager.init_app(app)

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

# --- AUTH ROUTES ---

@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        name = request.form.get('name')
        course = request.form.get('course')

        user = User.query.filter_by(username=username).first()
        if user:
            flash('Username already exists.', 'danger')
            return redirect(url_for('signup'))

        new_user = User(
            username=username, 
            password=generate_password_hash(password, method='pbkdf2:sha256'),
            name=name,
            course=course
        )
        db.session.add(new_user)
        db.session.commit()
        
        login_user(new_user)
        return redirect(url_for('dashboard'))
    
    return render_template('signup.html')

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        user = User.query.filter_by(username=username).first()

        if not user or not check_password_hash(user.password, password):
            flash('Login failed. Check your credentials.', 'danger')
            return redirect(url_for('login'))

        login_user(user)
        return redirect(url_for('dashboard'))
    
    return render_template('login.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('login'))

# --- MAIN ROUTES ---

@app.route('/')
@login_required
def dashboard():
    recommendations = get_ai_recommendations(current_user)
    
    # Get today's tasks
    today = date.today()
    todays_tasks = ScheduleItem.query.filter_by(user_id=current_user.id, date=today).all()
    
    # Summary stats
    total_subjects = len(current_user.subjects)
    completed_topics = Topic.query.join(Subject).filter(Subject.user_id == current_user.id, Topic.is_completed == True).count()
    total_topics = Topic.query.join(Subject).filter(Subject.user_id == current_user.id).count()
    
    progress_pct = (completed_topics / total_topics * 100) if total_topics > 0 else 0
    
    return render_template('dashboard.html', 
                           user=current_user,
                           recommendations=recommendations,
                           todays_tasks=todays_tasks,
                           total_subjects=total_subjects,
                           progress_pct=int(progress_pct))

@app.route('/subjects', methods=['GET', 'POST'])
@login_required
def subjects():
    if request.method == 'POST':
        name = request.form.get('name')
        exam_date_str = request.form.get('exam_date')
        confidence = int(request.form.get('confidence', 3))
        
        exam_date = datetime.strptime(exam_date_str, '%Y-%m-%d')
        
        new_subject = Subject(name=name, exam_date=exam_date, confidence_level=confidence, user_id=current_user.id)
        db.session.add(new_subject)
        db.session.commit()
        flash(f'Subject {name} added!', 'success')
        return redirect(url_for('subjects'))

    all_subjects = Subject.query.filter_by(user_id=current_user.id).all()
    return render_template('subjects.html', subjects=all_subjects)

@app.route('/edit_subject/<int:subject_id>', methods=['POST'])
@login_required
def edit_subject(subject_id):
    subject = Subject.query.get_or_404(subject_id)
    if subject.user_id != current_user.id:
        return abort(403)
    
    subject.name = request.form.get('name')
    exam_date_str = request.form.get('exam_date')
    subject.confidence_level = int(request.form.get('confidence', 3))
    
    if exam_date_str:
        subject.exam_date = datetime.strptime(exam_date_str, '%Y-%m-%d')
    
    db.session.commit()
    flash('Subject updated!', 'success')
    return redirect(url_for('subjects'))

@app.route('/delete_subject/<int:subject_id>', methods=['POST'])
@login_required
def delete_subject(subject_id):
    subject = Subject.query.get_or_404(subject_id)
    if subject.user_id != current_user.id:
        return abort(403)
    
    # Schedule items and topics will be deleted via cascade
    db.session.delete(subject)
    db.session.commit()
    flash('Subject deleted!', 'success')
    return redirect(url_for('subjects'))

@app.route('/add_topic/<int:subject_id>', methods=['POST'])
@login_required
def add_topic(subject_id):
    name = request.form.get('name')
    new_topic = Topic(name=name, subject_id=subject_id)
    db.session.add(new_topic)
    db.session.commit()
    return redirect(url_for('subjects'))

@app.route('/toggle_topic/<int:topic_id>', methods=['GET', 'POST', 'PATCH'])
@login_required
def toggle_topic(topic_id):
    topic = Topic.query.get_or_404(topic_id)
    if topic.subject.user_id != current_user.id:
        return abort(403)
        
    topic.is_completed = not topic.is_completed
    db.session.commit()
    
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json:
        return jsonify({
            'success': True, 
            'is_completed': topic.is_completed,
            'topic_id': topic.id
        })
        
    return redirect(request.referrer or url_for('dashboard'))

@app.route('/edit_topic/<int:topic_id>', methods=['POST'])
@login_required
def edit_topic(topic_id):
    topic = Topic.query.get_or_404(topic_id)
    if topic.subject.user_id != current_user.id:
        return abort(403)
    
    topic.name = request.form.get('name')
    db.session.commit()
    return redirect(url_for('subjects'))

@app.route('/delete_topic/<int:topic_id>', methods=['POST'])
@login_required
def delete_topic(topic_id):
    topic = Topic.query.get_or_404(topic_id)
    if topic.subject.user_id != current_user.id:
        return abort(403)
    
    db.session.delete(topic)
    db.session.commit()
    return redirect(url_for('subjects'))

@app.route('/generate_schedule', methods=['GET', 'POST'])
@login_required
def gen_schedule():
    # Clear existing schedule first
    ScheduleItem.query.filter_by(user_id=current_user.id).filter(ScheduleItem.date >= date.today()).delete()
    
    new_items = generate_schedule(current_user)
    for item in new_items:
        si = ScheduleItem(**item)
        db.session.add(si)
    
    db.session.commit()
    
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json:
        return jsonify({'success': True, 'message': 'New schedule generated successfully!'})
        
    flash('New schedule generated successfully!', 'success')
    return redirect(url_for('timetable'))

@app.route('/timetable')
@login_required
def timetable():
    # Calculate start of this week (Monday)
    today = date.today()
    start_of_week = today - timedelta(days=today.weekday())
    end_of_week = start_of_week + timedelta(days=6)
    
    # Get all schedule items for the week
    items = ScheduleItem.query.filter_by(user_id=current_user.id).filter(
        ScheduleItem.date >= start_of_week,
        ScheduleItem.date <= end_of_week
    ).all()
    
    # Organize items by day for the grid
    week_data = {i: [] for i in range(7)} # 0=Mon, 6=Sun
    for item in items:
        day_idx = item.date.weekday()
        week_data[day_idx].append(item)
    
    # Sort items in each day by start time
    for day in week_data:
        week_data[day].sort(key=lambda x: x.start_time)

    # For manual adding, get subjects
    all_subjects = Subject.query.filter_by(user_id=current_user.id).all()
    
    return render_template('timetable.html', 
                          week_data=week_data, 
                          start_of_week=start_of_week,
                          subjects=all_subjects,
                          timedelta=timedelta,
                          todays_date=today)

@app.route('/api/timetable/add', methods=['POST'])
@login_required
def add_timetable_item():
    data = request.form
    topic_id = data.get('topic_id')
    date_str = data.get('date')
    start_time = data.get('start_time')
    end_time = data.get('end_time')
    
    new_item = ScheduleItem(
        user_id=current_user.id,
        topic_id=topic_id,
        date=datetime.strptime(date_str, '%Y-%m-%d').date(),
        start_time=start_time,
        end_time=end_time
    )
    db.session.add(new_item)
    db.session.commit()
    flash('Manual entry added to timetable!', 'success')
    return redirect(url_for('timetable'))

@app.route('/api/timetable/delete/<int:item_id>', methods=['POST'])
@login_required
def delete_timetable_item(item_id):
    item = ScheduleItem.query.get_or_404(item_id)
    if item.user_id != current_user.id:
        return abort(403)
    db.session.delete(item)
    db.session.commit()
    flash('Entry removed.', 'info')
    return redirect(url_for('timetable'))

@app.route('/api/timetable/auto-fill', methods=['POST'])
@login_required
def auto_fill_timetable():
    item_data = fill_next_available_slot(current_user)
    if item_data:
        new_item = ScheduleItem(**item_data)
        db.session.add(new_item)
        db.session.commit()
        return jsonify({'success': True, 'message': 'Next slot filled by AI!'})
    return jsonify({'success': False, 'message': 'No available slots found or no topics left.'})

@app.route('/focus')
@login_required
def focus_mode():
    return render_template('focus.html')

@app.route('/analytics')
@login_required
def analytics():
    # Gather data for Chart.js
    labels = []
    data = []
    for s in current_user.subjects:
        labels.append(s.name)
        comp = [t for t in s.topics if t.is_completed]
        total = len(s.topics)
        pct = (len(comp) / total * 100) if total > 0 else 0
        data.append(pct)
        
    return render_template('analytics.html', labels=labels, data=data)

# --- CHATBOT API ---

@app.route('/api/chat', methods=['GET', 'POST'])
@login_required
def chat():
    if request.method == 'GET':
        history = ChatMessage.query.filter_by(user_id=current_user.id).order_by(ChatMessage.timestamp.asc()).all()
        return jsonify([{
            'message': m.message,
            'is_user': m.is_user,
            'timestamp': m.timestamp.isoformat()
        } for m in history])

    if request.method == 'POST':
        user_message = request.json.get('message')
        if not user_message:
            return jsonify({'error': 'No message provided'}), 400

        # Save user message
        msg = ChatMessage(user_id=current_user.id, message=user_message, is_user=True)
        db.session.add(msg)
        
        # Generate bot response
        bot_response = generate_bot_response(current_user, user_message)
        
        # Save bot response
        bot_msg = ChatMessage(user_id=current_user.id, message=bot_response, is_user=False)
        db.session.add(bot_msg)
        
        db.session.commit()
        
        return jsonify({
            'response': bot_response,
            'timestamp': bot_msg.timestamp.isoformat()
        })

def generate_bot_response(user, text):
    # Try Gemini if key is available
    load_dotenv(override=True)
    api_key = os.environ.get("GEMINI_API_KEY") 
    
    if api_key:
        try:
            client = genai.Client(api_key=api_key)
            
            # Fetch recent history (last 5 messages)
            history = ChatMessage.query.filter_by(user_id=user.id).order_by(ChatMessage.timestamp.desc()).limit(5).all()
            history.reverse() # Back to chronological
            
            history_str = "\n".join([f"{'User' if m.is_user else 'Nexus'}: {m.message}" for m in history])
            
            # Context construction
            subjects = [f"{s.name} (Confidence: {s.confidence_level}/5)" for s in user.subjects]
            progress = Topic.query.join(Subject).filter(Subject.user_id == user.id, Topic.is_completed == True).count()
            total = Topic.query.join(Subject).filter(Subject.user_id == user.id).count()
            
            prompt = f"""
            System: You are 'Nexus', a professional, high-end AI tutor and personal study optimization strategist.
            Your tone is authoritative yet encouraging, clear, and highly efficient. 
            You can answer ANY question, including subjects like Math, Science, History, or general life/technical questions, but always look for ways to relate it back to the user's progress if helpful.
            
            User Context:
            - User Name: {user.name}
            - Current Course: {user.course}
            - Tracked Subjects: {', '.join(subjects) if subjects else 'None yet'}
            - Progress: {progress}/{total} topics completed.
            
            Recent Conversation History:
            {history_str}
            
            New User Message: {text}
            
            Response Instructions:
            1. Respond as Nexus.
            2. Use Markdown for formatting (bold, lists, code blocks).
            3. Be comprehensive but concise.
            4. If the question is far from their studies, answer it professionally and then briefly ask if they want to get back to their optimization plan.
            """
            
            response = client.models.generate_content(
                model='gemini-2.5-flash',
                contents=prompt
            )
            return response.text
        except Exception as e:
            # Fallback below
            pass
            
    # Fallback/Default Logic
    text = text.lower()
    
    if "study today" in text or "what should i study" in text:
        today = date.today()
        tasks = ScheduleItem.query.filter_by(user_id=user.id, date=today).all()
        if tasks:
            task_list = ", ".join([t.topic.name for t in tasks])
            return f"Today me plan includes: {task_list}. Focus on completing these to stay on track!"
        return "You have nothing scheduled for today. Use the Timetable to generate a new optimized study plan!"

    if "weakest" in text or "struggling" in text:
        weakest = Subject.query.filter_by(user_id=user.id).order_by(Subject.confidence_level.asc()).first()
        if weakest:
            return f"Based on your data, your weakest subject is '{weakest.name}' with a confidence of {weakest.confidence_level}/5. I recommend prioritizing its topics in your weekly grid."
        return "I don't have enough data yet. Add some subjects and topics first!"

    if "improve" in text or "ways to improve" in text or "suggest" in text:
        return "To improve your experience, I suggest: 1. Implementing a Flashcard system with Spaced Repetition, 2. Adding Heatmaps for focus consistency, and 3. Enabling Peer Study Groups. Which one should we work on first?"

    if "plan" in text or "suggest" in text:
        recommendations = get_ai_recommendations(user)
        return f"Strategic Insight: {recommendations[0]}"

    if "hello" in text or "hi" in text:
        return f"Greetings {user.name}. I am your Intelligence Console. Systems are primed. How shall we optimize your study session today?"

    return "I am here to assist. You can ask about your weakest subjects, today's schedule, or platform improvements."

if __name__ == '__main__':
    with app.app_context():
        db.create_all()
    app.run(debug=True)
