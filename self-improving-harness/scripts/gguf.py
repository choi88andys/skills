"""Optional local llama.cpp adapter. Run with a trusted, preinstalled model and Python -I."""
import json
import sys

from llama_cpp import Llama

body = json.load(sys.stdin)
model = Llama(model_path=sys.argv[1], n_ctx=8192, verbose=False)
options = {"response_format": {"type": "json_object"}} if body["structured"] else {}
result = model.create_chat_completion(messages=[
    {"role": "system", "content": body["instructions"]},
    {"role": "user", "content": body["prompt"]}],
    max_tokens=body["limit"], temperature=0, **options)
print(json.dumps({"text": result["choices"][0]["message"]["content"], "tokens": result["usage"]["total_tokens"]}))
