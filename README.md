# 🎵 Music Recommender Simulation

## Project Summary

In this project you will build and explain a small music recommender system.

Your goal is to:

- Represent songs and a user "taste profile" as data
- Design a scoring rule that turns that data into recommendations
- Evaluate what your system gets right and wrong
- Reflect on how this mirrors real world AI recommenders

Replace this paragraph with your own summary of what your version does.

---

## How The System Works

Each song includes its genre, mood, energy, tempo, valence, danceability, and acousticness, alongside its title and artist. A user profile supplies preferred genre and mood, target energy, and whether they prefer acoustic music; it can also include targets for tempo, valence, and danceability. The acoustic preference maps to a target acousticness of 1 for acoustic and 0 for non-acoustic.

The scoring plan is out of 100 points when all preferences are supplied:

- Exact genre match: 30 points
- Exact mood match: 30 points
- Similarity for energy, tempo, valence, danceability, and acousticness: up to 8 points each

Genre and mood matches are exact and case-insensitive. Numeric similarity falls as a song's value moves away from the user's target. Energy, valence, danceability, and acousticness use a 0-1 scale; tempo uses a 160 BPM comparison range. A numeric feature is skipped when the user has not supplied a target for it. Genre and mood together are worth more than all five numeric features combined, keeping those core preferences influential.

The recommender scores each song, sorts by score from highest to lowest, and returns the top requested results with an explanation of the matches. This is an initial weighting plan: feedback such as likes and skips can guide later adjustments, while keeping genre and mood more influential than the numeric features overall.

### Algorithm Recipe

1. Add 30 points for each exact, case-insensitive genre or mood match.
2. For each numeric preference supplied, calculate similarity as `max(0, 1 - abs(song_value - target_value) / comparison_range)`. Use a comparison range of 1 for 0-1 features and 160 BPM for tempo, then multiply the similarity by 8. Skip numeric features without a target.
3. Sum the match points to get each song's score (up to 100 when every preference is supplied).
4. Sort songs by score in descending order and return the top requested songs with an explanation of their matching features.

### Potential Biases

Genre and mood have equal weights, but exact-label matching may still rank a song below its actual similarity: a different genre label gets no genre points even when the song is stylistically close, and a mood-only match can lose to a genre-only match when numeric scores differ. The small catalog and fixed weights may also overrepresent the genres and moods that appear most often. Feedback and a more diverse catalog can help reveal these effects.

---

## Getting Started

### Setup

1. Create a virtual environment (optional but recommended):

   ```bash
   python -m venv .venv
   source .venv/bin/activate      # Mac or Linux
   .venv\Scripts\activate         # Windows

2. Install dependencies

```bash
pip install -r requirements.txt
```

3. Run the app:

```bash
python -m src.main
```

### Running Tests

Run the starter tests with:

```bash
pytest
```

You can add more tests in `tests/test_recommender.py`.

---

## Sample Recommendation Output

Paste a sample of your recommender's output here as a text block so a reader can see what it produces:

```
# e.g.:
# User profile: genre=indie, mood=chill, energy=low
# Recommendations:
#   1. ...
#   2. ...
#   3. ...
```

**Screenshot or video** *(optional)*: <!-- Insert a screenshot or demo video link here -->

---

## Experiments You Tried

Use this section to document the experiments you ran. For example:

- What happened when you changed the weight on genre from 2.0 to 0.5
- What happened when you added tempo or valence to the score
- How did your system behave for different types of users

---

## Limitations and Risks

Summarize some limitations of your recommender.

Examples:

- It only works on a tiny catalog
- It does not understand lyrics or language
- It might over favor one genre or mood

You will go deeper on this in your model card.

---

## Reflection

Read and complete `model_card.md`:

[**Model Card**](model_card.md)

Write 1 to 2 paragraphs here about what you learned:

- about how recommenders turn data into predictions
- about where bias or unfairness could show up in systems like this



