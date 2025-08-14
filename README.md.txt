# SDC Test Selector — Submission

How to build and run the selector (Docker)
1) Open a terminal in this folder
2) docker build -t my-selector-image .
3) docker run -d --name my-selector -p 4545:4545 my-selector-image -p 4545

How to evaluate (local)
In the competition repo under evaluator/:
  python -m venv .venv
  . .venv/Scripts/activate
  pip install -r requirements.txt
  python evaluation.py -u localhost:4545 --tests sample_tests/sdc-test-data.json
