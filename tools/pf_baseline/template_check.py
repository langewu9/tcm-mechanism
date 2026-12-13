"""Compare local prompt rendering with the bundled tokenizer. Synthetic messages only."""
import json
import urllib.request

from jinja2.sandbox import ImmutableSandboxedEnvironment

from diagnose import MODEL_DIR
from evaluate import BASE, NoRedirect
from protocol import PARSE_PROMPT


def inspect():
    config = json.loads((MODEL_DIR / "weights/tokenizer_config.json").read_text("utf-8"))
    key = (MODEL_DIR / "service.key").read_text().strip()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    def local(route, body=None):
        req = urllib.request.Request(BASE.removesuffix("v1/") + route,
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
        with opener.open(req, timeout=20) as response:
            return json.loads(response.read(500000))
    props = local("props")
    env = ImmutableSandboxedEnvironment(trim_blocks=True, lstrip_blocks=True)
    template = env.from_string(config["chat_template"])
    user = {"role": "user", "content": "请检索合成记录。"}
    two = [{"role": "system", "content": PARSE_PROMPT}, user]
    probes = {"system_user": two, "user_only": [user],
              "multi": two + [{"role": "assistant", "content": "合成回复。"}, user]}
    result = {"same_template_text": props.get("chat_template") == config["chat_template"],
              "same_eos": props.get("eos_token") == config["eos_token"]}
    for label, messages in probes.items():
        expected = template.render(messages=messages, add_generation_prompt=True, tools=None)
        actual = local("apply-template", {"messages": messages})["prompt"]
        result[label] = {"same": actual == expected, "tokenizer_chars": len(expected), "server_chars": len(actual)}
    return result


if __name__ == "__main__":
    print(json.dumps(inspect(), indent=2))
