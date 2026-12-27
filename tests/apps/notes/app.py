"""A small project of somebody's own (../from_git.py): some words, in a file of SQLite beside the code, as the tutorials have it,
and its own address, which nobody has told it."""
import os

from flask import Flask, jsonify, request
from flask_sqlalchemy import SQLAlchemy

TITLE = "The first version"

app = Flask(__name__)
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///notes.db"
db = SQLAlchemy(app)


class Note(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    text = db.Column(db.Text, nullable=False)


with app.app_context():
    db.create_all()


@app.route("/", methods=["GET", "POST"])
def home():
    if request.method == "POST":
        db.session.add(Note(text=request.form["text"]))
        db.session.commit()
    return jsonify(title=TITLE, notes=[note.text for note in Note.query.order_by(Note.id)], address=os.environ.get("APP_URL"))
