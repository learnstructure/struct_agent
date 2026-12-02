"""
Edit the model open in SAP2000 or ETABS from a prompt, with the engineer's confirmation (MODEL_EDITS_PLAN.md).

This script is the command-line host. The language model only proposes a change list (``propose_fix``). The script
prints the list and asks ``Apply? [y/N]`` itself, and only a ``y`` typed here applies the list
(``runner.confirm_edit``). The model never confirms.

Prerequisites: SAP2000 27 or ETABS 23 running with an analysed model (locked), and a provider for ``get_provider``
(for example Ollama with a tool-calling model).

Usage:
    python struct_agent/examples/edit_open_model.py sap2000 ollama qwen3:32b
"""

import sys

from struct_agent import AgentRunner, EditProposalEvent, TextChunkEvent, get_provider


def main(program: str, provider: str, model: str) -> None:
    runner = AgentRunner(provider=get_provider(provider, model=model))
    prompt = (f"Read the results of the model open in {program}, check RC02, and propose the fix of the response "
              "spectrum scale factor.")
    for event in runner.run_stream(prompt):
        if isinstance(event, TextChunkEvent):
            print(event.chunk)
        elif isinstance(event, EditProposalEvent):
            print("\n".join(event.lines))
            answer = input(f"Apply change list {event.change_list.id}? [y/N] ").strip().lower()
            if answer == "y":
                entry = runner.confirm_edit(event.change_list.id, event.change_list.digest, "cli")
                print(f"{entry.status}: the model is not saved; save it and run the analysis in {program}.")
            else:
                runner.reject_edit(event.change_list.id)
                print("Rejected; nothing was changed.")


if __name__ == "__main__":
    main(*sys.argv[1:4])
