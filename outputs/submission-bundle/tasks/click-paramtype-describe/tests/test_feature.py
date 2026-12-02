import click


def test_paramtype_describe_without_param():
    info = click.INT.describe()
    assert info == {
        "type": "integer",
        "metavar": None,
        "is_composite": False,
        "envvar_list_splitter": None,
    }


def test_paramtype_describe_with_param_and_composite():
    opt = click.Option(["--pair"], type=click.Tuple([click.STRING, click.INT]))
    cmd = click.Command("demo", params=[opt])
    ctx = click.Context(cmd)
    info = opt.type.describe(param=opt, ctx=ctx)
    assert info["type"] == "tuple"
    assert info["is_composite"] is True
    assert info["metavar"] == "<TEXT INTEGER>..."
