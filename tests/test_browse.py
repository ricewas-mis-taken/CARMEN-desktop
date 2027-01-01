"""Browsing is a separate Claude with the Chrome tools only, and its answer is said when it is done."""
import browse


class Done:
    returncode = 0

    def communicate(self, prompt, timeout=None):
        self.prompt = prompt
        return "Calc is due Friday.", ""

    def poll(self):
        return 0


def test_browsing_gets_only_chrome_and_reports_back(monkeypatch):
    monkeypatch.setattr(browse.shutil, "which", lambda name: "claude")
    command = browse.command("claude")
    assert command[command.index("--tools") + 1] == "" and "--chrome" in command
    process, said = Done(), []
    browse._wait(process, "task", said.append)
    assert said == ["Calc is due Friday."] and process.prompt == "task"
