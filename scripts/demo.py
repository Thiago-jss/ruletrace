import argparse
import json
import os
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import UUID


def wait_for_api(base: str, *, timeout: float = 30) -> None:
    deadline = monotonic() + timeout
    while (remaining := deadline - monotonic()) > 0:
        try:
            with urlopen(Request(base + "/health"), timeout=min(2, remaining)) as response:
                if json.loads(response.read(4096)) == {"status": "ok"}:
                    return
        except (URLError, OSError, ValueError):
            pass
        sleep(min(0.5, max(0, deadline - monotonic())))
    raise SystemExit("A API não respondeu ao /health dentro do prazo. Confira o Compose.")


def ask(base: str, question: str, as_of: str, **kwargs):
    body = json.dumps({"question": question, "as_of": as_of, **kwargs}).encode()
    request = Request(base + "/ask", data=body, headers={"content-type": "application/json"})
    with urlopen(request, timeout=150) as response:
        return json.load(response), response.headers.get("X-RuleTrace-Trace-Id")


def langsmith_demo(base: str) -> None:
    answer, trace_id = ask(
        base, "Qual é o prazo para corrigir a inscrição?", "2026-06-03", category="expositor"
    )
    try:
        trace = UUID(trace_id or "")
    except ValueError:
        raise SystemExit(
            "Sem X-RuleTrace-Trace-Id: confira se a exportação foi habilitada na API."
        ) from None
    if answer["status"] != "answered" or not answer["citations"]:
        raise SystemExit(f"A consulta não retornou resposta citada (trace_id={trace}).")
    print(f"Consulta concluída: trace_id={trace}")
    print("Confirme esse ID e os spans no projeto ruletrace-lab. O ID local não confirma ingestão.")


def normal_demo(base: str) -> None:
    current, _ = ask(base, "Ainda posso corrigir a inscrição EVT-042?", "2026-06-03")
    assert current["status"] == "answered", current
    assert current["registration"] == {
        "id": "EVT-042",
        "category": "expositor",
        "status": "incompleta",
    }
    assert any(
        item["rule_id"] == "correcao" and item["version"] == "2.0" for item in current["citations"]
    )
    assert "15 de junho" in current["answer"] or "15/06" in current["answer"]

    old, _ = ask(
        base,
        "Um expositor podia corrigir uma inscrição incompleta?",
        "2026-05-20",
        category="expositor",
    )
    assert old["status"] == "answered", old
    assert any(
        item["rule_id"] == "correcao" and item["version"] == "1.0" for item in old["citations"]
    )
    assert all(item["version"] != "2.0" for item in old["citations"])

    missing, _ = ask(base, "Qual será o valor do estacionamento na edição de 2027?", "2026-06-03")
    assert missing["status"] == "insufficient_evidence" and not missing["citations"], missing

    for label, item in (
        ("Regra vigente e consulta da inscrição", current),
        ("Regra histórica", old),
        ("Fora do corpus", missing),
    ):
        print(label + ": " + item["answer"])
        for citation in item["citations"]:
            print(f"  ↳ {citation['source']} v{citation['version']} — {citation['locator']}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Executa os cenários fictícios no RuleTrace.")
    parser.add_argument("--langsmith", action="store_true", help="Consulta única com ID de trace")
    args = parser.parse_args(argv)
    base = os.getenv("RULETRACE_API_URL", "http://127.0.0.1:8120").rstrip("/")
    wait_for_api(base)
    (langsmith_demo if args.langsmith else normal_demo)(base)


if __name__ == "__main__":
    main()
