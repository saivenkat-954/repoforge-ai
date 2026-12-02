from click.shell_completion import CompletionItem


def test_completion_item_to_dict_basic_and_metadata():
    item = CompletionItem("run", type="plain", help="Run task", group="cmds")
    item._info["value"] = "ignored"
    assert item.to_dict() == {
        "value": "run",
        "type": "plain",
        "help": "Run task",
        "group": "cmds",
    }


def test_completion_item_to_dict_include_none_help():
    item = CompletionItem("build")
    assert item.to_dict() == {"value": "build", "type": "plain"}
    assert item.to_dict(include_none_help=True) == {
        "value": "build",
        "type": "plain",
        "help": None,
    }
