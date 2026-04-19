from app import app, db, User, Subject, Topic
from werkzeug.security import generate_password_hash
from datetime import datetime, timedelta

def seed():
    with app.app_context():
        # Clear existing
        db.drop_all()
        db.create_all()

        # Create Demo User
        demo_user = User(
            username="demo",
            password=generate_password_hash("demo123", method='pbkdf2:sha256'),
            name="Demo Student",
            course="Software Engineering"
        )
        db.session.add(demo_user)
        db.session.commit()

        # Subjects
        subjects_data = [
            ("Data Structures", 10, 2), # name, days from now, confidence
            ("Machine Learning", 15, 3),
            ("Database Systems", 5, 1),
            ("Web Tech", 20, 4)
        ]

        for name, days, conf in subjects_data:
            exam_date = datetime.now() + timedelta(days=days)
            s = Subject(name=name, exam_date=exam_date, confidence_level=conf, user_id=demo_user.id)
            db.session.add(s)
            db.session.commit()

            # Add some topics
            for i in range(1, 6):
                t = Topic(name=f"Topic {i} for {name}", subject_id=s.id, is_completed=(i == 1))
                db.session.add(t)
            db.session.commit()

        print("Database seeded successfully!")
        print("Login with: demo / demo123")

if __name__ == "__main__":
    seed()
