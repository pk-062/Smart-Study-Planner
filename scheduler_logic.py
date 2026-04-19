from datetime import datetime, timedelta
import math
from models import Topic, Subject

def calculate_priority(subject, topics_count):
    """
    Calculate a priority score for a subject.
    Higher score = more important.
    """
    now = datetime.now()
    days_to_exam = (subject.exam_date - now).days
    
    # Avoid division by zero or negative days
    days_to_exam = max(1, days_to_exam)
    
    # 1. Exam Proximity Score (0 to 15)
    # Scaled more aggressively for near-term exams
    proximity_score = max(0, (45 - days_to_exam) / 3) 
    
    # 2. Confidence Score (1 to 10)
    # Confidence Level is 1-5 where 1 is weak, 5 is strong.
    # Inverse scaling: low confidence = high priority.
    confidence_factor = (6 - subject.confidence_level) * 2.0
    
    # 3. Topic Volume Factor
    volume_factor = min(10, topics_count * 0.5)
    
    total_priority = proximity_score + confidence_factor + volume_factor
    return total_priority

def generate_schedule(user, days=7):
    """
    Generates a daily study schedule for the user.
    Improved to handle low-share subjects and ensure consistent generation.
    """
    subjects = user.subjects
    if not subjects:
        return []

    # Filter subjects that still have topics
    subjects_with_topics = []
    for s in subjects:
        pending_topics = [t for t in s.topics if not t.is_completed]
        if pending_topics:
            subjects_with_topics.append((s, pending_topics))

    if not subjects_with_topics:
        return []

    # Calculate Priorities
    scored_subjects = []
    total_priority_sum = 0
    for s, pending in subjects_with_topics:
        priority = calculate_priority(s, len(pending))
        scored_subjects.append({
            'subject': s,
            'pending_topics': list(pending), # Clone list to avoid pop issues globally
            'priority': priority
        })
        total_priority_sum += priority

    # User's daily bandwidth - default to 4 hours if not specified
    daily_hours = 4.0 
    new_schedule_items = []
    today = datetime.now().date()

    for d in range(days):
        current_date = today + timedelta(days=d)
        start_time_counter = 9.0 # 9:00 AM start
        
        # Sort by priority for this day's allocation
        scored_subjects.sort(key=lambda x: x['priority'], reverse=True)
        
        for item in scored_subjects:
            if not item['pending_topics']:
                continue
                
            # Time share for this subject today
            share = (item['priority'] / total_priority_sum) * daily_hours
            
            # Minimum slot is 45 mins (0.75h) to ensure meaningful study
            # If priority is too low for 45m, still give it if it's the highest remaining or rotate
            share = max(0.75, share) 
            
            # Constrain to 3 hours max per single subject per day to prevent burnout
            share = min(3.0, share)
            
            if start_time_counter + share > 20: # Don't study past 8 PM
                continue

            topic = item['pending_topics'].pop(0)
            
            # Format times
            start_h = int(start_time_counter)
            start_m = int(round((start_time_counter % 1) * 60))
            
            end_time_counter = start_time_counter + share
            end_h = int(end_time_counter)
            end_m = int(round((end_time_counter % 1) * 60))
            
            # Handle minute overflow (e.g. 60m -> 0m + 1h)
            if start_m >= 60:
                start_h += 1
                start_m -= 60
            if end_m >= 60:
                end_h += 1
                end_m -= 60

            start_str = f"{start_h:02d}:{start_m:02d}"
            end_str = f"{end_h:02d}:{end_m:02d}"
            
            new_item = {
                'topic_id': topic.id,
                'user_id': user.id,
                'date': current_date,
                'start_time': start_str,
                'end_time': end_str
            }
            new_schedule_items.append(new_item)
            
            # 15 min break after every session
            start_time_counter = end_time_counter + 0.25 

    return new_schedule_items

def get_ai_recommendations(user):
    """
    Rich, data-driven recommendations for the dashboard.
    """
    recommendations = []
    subjects = user.subjects
    
    if not subjects:
        return ["👋 **Welcome!** Add your first subject in the Syllabus tab to receive personalized study intelligence."]

    now = datetime.now()
    
    # 1. Urgent Exams (within 10 days)
    urgent = [s for s in subjects if (s.exam_date - now).days <= 10 and (s.exam_date - now).days >= 0]
    if urgent:
        s = urgent[0]
        days = (s.exam_date - now).days
        recommendations.append(f"🚩 **CRITICAL FOCUS**: Your {s.name} exam is in **{days} days**! Prioritize high-yield topics today.")

    # 2. Weakness Detection
    weak_subjects = sorted([s for s in subjects if s.confidence_level <= 2], key=lambda x: x.confidence_level)
    if weak_subjects:
        ws = weak_subjects[0]
        pending = [t for t in ws.topics if not t.is_completed]
        if pending:
            recommendations.append(f"🧠 **Topic Priority**: You're struggling with **{ws.name}**. Mastering '{pending[0].name}' today will build significant momentum.")

    # 3. Overall Progress
    total_topics = Topic.query.join(Subject).filter(Subject.user_id == user.id).count() 
    completed_topics = Topic.query.join(Subject).filter(Subject.user_id == user.id, Topic.is_completed == True).count()
    
    if total_topics > 0:
        pct = (completed_topics / total_topics) * 100
        if pct > 90:
            recommendations.append("✨ **Final Stretch**: You've covered 90% of your syllabus! Focus on light revision to maximize retention.")
        elif pct > 50:
            recommendations.append(f"📈 **Great Momentum**: You're {int(pct)}% through! Keep this up to finish your syllabus ahead of schedule.")

    recommendations.append("⏱️ **Efficiency Tip**: Use the Focus Mode timer for deep work blocks. It's proven to improve retention by 25%.")

    return recommendations if recommendations else ["Consistency is the key to mastery. Keep it up!"]

def get_slot_recommendation(user, date_obj, start_time_str):
    """
    Recommends the best topic for a specific time slot.
    """
    subjects = user.subjects
    if not subjects:
        return None

    # Calculate priorities for all pending topics
    candidates = []
    for s in subjects:
        pending = [t for t in s.topics if not t.is_completed]
        if pending:
            priority = calculate_priority(s, len(pending))
            for t in pending:
                candidates.append((priority, t))

    if not candidates:
        return None

    # Sort by priority and return the top one
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1] # Return the topic object

def fill_next_available_slot(user):
    """
    Automatically finds the next logical gap in the timetable and fills it.
    """
    from datetime import date as date_type
    today = date_type.today()
    
    # Simple logic: check today and next 7 days for gaps
    for d_offset in range(7):
        target_date = today + timedelta(days=d_offset)
        # Check existing items
        existing = [item for item in user.schedule if item.date == target_date]
        if not existing:
            best_topic = get_slot_recommendation(user, target_date, "09:00")
            if best_topic:
                return {
                    'topic_id': best_topic.id,
                    'user_id': user.id,
                    'date': target_date,
                    'start_time': "09:00",
                    'end_time': "10:30"
                }
    return None
