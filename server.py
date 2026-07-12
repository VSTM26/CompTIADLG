import datetime
from flask import Flask, request, jsonify, render_template
from flask_cors import CORS

from quantum_surge.models import UserProgress, Question
from quantum_surge.knowledge_base import DOMAINS, TOPICS
from quantum_surge.instructor import InstructorAgent
from quantum_surge.assessment_engine import AssessmentEngine
from quantum_surge.rag_service import RAGService
from quantum_surge.search_service import SearchService

app = Flask(__name__, static_folder='static', template_folder='templates')
CORS(app)

@app.after_request
def add_tunnel_headers(response):
    response.headers['ngrok-skip-browser-warning'] = 'true'
    response.headers['Access-Control-Allow-Origin'] = '*'
    return response

# Global variables for prototype simulation
user_progress = UserProgress(username="Veteran Scholar")
instructor = InstructorAgent("military_analogy")
rag_service = RAGService()

# Seed default progress confidence levels
for tid in TOPICS.keys():
    user_progress.confidence_ratings[tid] = 2  # default confidence score (needs improvement)
user_progress.update_weak_areas(list(TOPICS.keys()))

# Temporary session caches for generated quiz questions
quiz_cache = {}  # session/user -> list of generated Question objects

@app.route('/')
def home():
    return render_template('index.html')

@app.route('/api/progress', methods=['GET'])
def get_progress():
    user_progress.update_weak_areas(list(TOPICS.keys()))
    
    # Calculate statistics matching the reference screenshots
    total_materials = len(user_progress.completed_topics)
    
    # Count of reviews taken
    reviews_count = len(user_progress.quiz_history)
    
    # Average confidence rating translated to a mastery percentage
    total_score = sum(user_progress.confidence_ratings.values())
    max_possible = len(TOPICS) * 5
    average_mastery = int((total_score / max_possible) * 100) if max_possible > 0 else 0

    # Build domain breakdown metrics
    serialized_domains = []
    for domain in DOMAINS:
        domain_confidence = 0
        domain_max = len(domain.topics) * 5
        serialized_topics = []
        for topic in domain.topics:
            conf = user_progress.confidence_ratings.get(topic.id, 2)
            domain_confidence += conf
            serialized_topics.append({
                "id": topic.id,
                "name": topic.name,
                "description": topic.description,
                "key_concepts": topic.key_concepts,
                "confidence": conf
            })
        
        domain_mastery_pct = int((domain_confidence / domain_max) * 100) if domain_max > 0 else 0
        
        serialized_domains.append({
            "id": domain.id,
            "name": domain.name,
            "description": domain.description,
            "mastery": domain_mastery_pct,
            "topics": serialized_topics
        })

    # Prepare recommended focus list
    recommended_focus = []
    for wa in user_progress.weak_areas:
        if wa in TOPICS:
            recommended_focus.append({
                "id": wa,
                "name": TOPICS[wa].name,
                "confidence": user_progress.confidence_ratings.get(wa, 2)
            })

    # Prepare activity logs
    activity_logs = []
    for q_attempt in user_progress.quiz_history:
        activity_logs.append({
            "timestamp": q_attempt.timestamp,
            "score": q_attempt.score,
            "total_questions": q_attempt.total_questions,
            "correct_answers": q_attempt.correct_answers,
            "breakdown": [
                {
                    "topic_name": TOPICS[tid].name if tid in TOPICS else tid,
                    "correct": stats["correct"],
                    "total": stats["total"]
                }
                for tid, stats in q_attempt.topic_breakdown.items()
            ]
        })

    return jsonify({
        "username": user_progress.username,
        "instructor_mode": instructor.mode,
        "average_mastery": average_mastery,
        "lessons_completed": total_materials,
        "reviews_completed": reviews_count,
        "domains": serialized_domains,
        "weak_areas": recommended_focus,
        "activity_logs": activity_logs
    })

@app.route('/api/instructor/mode', methods=['POST'])
def update_instructor_mode():
    data = request.json or {}
    mode = data.get("mode")
    if mode in ["military_analogy", "technical_breakdown"]:
        instructor.set_mode(mode)
        return jsonify({"status": "success", "mode": instructor.mode})
    return jsonify({"status": "error", "message": "Invalid mode"}), 400

@app.route('/api/assess', methods=['POST'])
def update_assessment():
    data = request.json or {}
    topic_id = data.get("topic_id")
    confidence = data.get("confidence")
    
    if topic_id in TOPICS and isinstance(confidence, int) and 1 <= confidence <= 5:
        user_progress.confidence_ratings[topic_id] = confidence
        user_progress.update_weak_areas(list(TOPICS.keys()))
        return jsonify({"status": "success", "confidence": confidence})
    return jsonify({"status": "error", "message": "Invalid parameters"}), 400

@app.route('/api/study/<topic_id>', methods=['GET'])
def get_explanation(topic_id):
    if topic_id not in TOPICS:
        return jsonify({"status": "error", "message": "Topic not found"}), 404
    
    topic = TOPICS[topic_id]
    
    # 1. RAG retrieval context from ChromaDB
    rag_context = rag_service.query_context(topic_id)
    
    # 2. DuckDuckGo search context
    search_context = SearchService.search_recent_threats(topic.name)
    
    # 3. Dynamic LLM Generation
    explanation = instructor.explain_topic(topic, user_progress, rag_context, search_context)
    
    # Track completion
    if topic_id not in user_progress.completed_topics:
        user_progress.completed_topics.append(topic_id)
        
    return jsonify({
        "topic_id": topic_id,
        "topic_name": topic.name,
        "explanation": explanation
    })

@app.route('/api/quiz/<topic_id>', methods=['GET'])
def get_quiz(topic_id):
    if topic_id not in TOPICS:
        return jsonify({"status": "error", "message": "Topic not found"}), 404
    
    # Get current user confidence on this topic to determine quiz difficulty
    confidence = user_progress.confidence_ratings.get(topic_id, 3)
    difficulty = "easy" if confidence <= 2 else ("hard" if confidence >= 4 else "medium")
    
    # Query ChromaDB RAG content for this topic
    rag_context = rag_service.query_context(topic_id)
    
    # Generate quiz dynamically using Ollama LLM
    questions = AssessmentEngine.generate_ai_quiz(user_progress, topic_id, rag_context, difficulty)
    
    # Cache generated questions for grading
    quiz_cache[user_progress.username] = questions

    serialized_questions = []
    for q in questions:
        serialized_questions.append({
            "id": q.id,
            "topic_id": q.topic_id,
            "topic_name": TOPICS[q.topic_id].name,
            "difficulty": q.difficulty,
            "scenario": q.scenario,
            "question_text": q.question_text,
            "options": q.options
        })
        
    return jsonify({"questions": serialized_questions})

@app.route('/api/quiz/grade', methods=['POST'])
def grade_quiz():
    data = request.json or {}
    user_answers = data.get("answers", {})  # e.g., {"q_se_1": "A"}
    
    # Retrieve cached generated questions
    cached_questions = quiz_cache.get(user_progress.username, [])
    
    if not cached_questions:
        return jsonify({"status": "error", "message": "No active quiz session found"}), 400
    
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    attempt = AssessmentEngine.grade_quiz(user_progress, cached_questions, user_answers, timestamp)
    
    # Prepare result explanations via AI
    explanations = []
    for q in cached_questions:
        ans = user_answers.get(q.id, "")
        was_correct = ans == q.correct_option
        explanations.append({
            "id": q.id,
            "was_correct": was_correct,
            "user_answer": ans,
            "correct_answer": q.correct_option,
            # Calls LLM to explain the result
            "explanation": instructor.explain_question_result(q, was_correct, ans)
        })
        
    user_progress.update_weak_areas(list(TOPICS.keys()))
    
    return jsonify({
        "score": attempt.score,
        "correct_answers": attempt.correct_answers,
        "total_questions": attempt.total_questions,
        "results": explanations
    })

@app.route('/api/chat', methods=['POST'])
def chat():
    data = request.json or {}
    query = data.get("query", "")
    context_label = data.get("context", "Dashboard")
    topic_id = data.get("topic_id")
    
    # Retrieve RAG context if querying inside a specific topic
    rag_context = ""
    search_context = ""
    if topic_id and topic_id in TOPICS:
        rag_context = rag_service.query_context(topic_id)
        search_context = SearchService.search_recent_threats(TOPICS[topic_id].name)
    
    system_instruction = (
        f"You are the Quantum Surge AI Security+ digital instructor. "
        f"The user is currently viewing: {context_label}. "
        f"Answer their questions concisely and clearly. Format your answers in markdown. "
    )
    if instructor.mode == "military_analogy":
        system_instruction += "Use military analogies or operations models where appropriate."
    else:
        system_instruction += "Focus on precise computer science/technical specifications."

    prompt = f"""
Query: {query}
ChromaDB Objective Context (RAG): {rag_context}
Live Threat context: {search_context}
"""
    try:
        payload = {
            "model": "gemma3:latest",
            "messages": [
                {"role": "system", "content": system_instruction},
                {"role": "user", "content": prompt}
            ],
            "stream": False
        }
        import requests
        response = requests.post("http://localhost:11434/api/chat", json=payload, timeout=30)
        if response.status_code == 200:
            ans = response.json().get("message", {}).get("content", "Error generating response.")
            return jsonify({"answer": ans})
    except Exception as e:
        return jsonify({"answer": f"**[Ollama local host connection failure]**\n\nUnable to reach LLM. Error details: `{str(e)}`"}), 500

    return jsonify({"answer": "Failed to complete generation."}), 500

@app.route('/api/rewrite', methods=['POST'])
def rewrite_sentence():
    data = request.json or {}
    text = data.get("text", "")
    
    if not text.strip():
        return jsonify({"status": "error", "message": "No text provided"}), 400
        
    prompt = f"""
Rewrite the following sentence or paragraph to be much simpler ("dumb it down"), easy to understand, and conversational.
Do not output introductory greetings, conversational context, or markdown headers. Just return the rewritten text directly.

Text to rewrite:
"{text}"
"""
    try:
        payload = {
            "model": "gemma3:latest",
            "messages": [
                {"role": "system", "content": "You are a helpful assistant that simplifies technical language. Return ONLY the simplified text. No quotes, no prefix."},
                {"role": "user", "content": prompt}
            ],
            "stream": False
        }
        import requests
        response = requests.post("http://localhost:11434/api/chat", json=payload, timeout=20)
        if response.status_code == 200:
            simplified = response.json().get("message", {}).get("content", "").strip()
            # Clean wrapping quotes if returned by the LLM
            if simplified.startswith('"') and simplified.endswith('"'):
                simplified = simplified[1:-1]
            return jsonify({"simplified": simplified})
    except Exception as e:
        return jsonify({"simplified": f"[AI error: {str(e)}]"}), 500

    return jsonify({"simplified": "[Failed to generate]"}), 500

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)
