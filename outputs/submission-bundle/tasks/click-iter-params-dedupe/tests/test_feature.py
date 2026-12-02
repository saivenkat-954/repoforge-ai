import click
from click.core import iter_params_for_processing


def test_iter_params_deduplicate_true_removes_duplicates_preserving_order():
    a = click.Option(["--a"])
    b = click.Option(["--b"], is_eager=True)
    result = iter_params_for_processing([a], [a, b, a, b], deduplicate=True)
    assert result == [b, a]


def test_iter_params_deduplicate_false_keeps_duplicates():
    a = click.Option(["--a"])
    b = click.Option(["--b"], is_eager=True)
    result = iter_params_for_processing([a], [a, b, a], deduplicate=False)
    assert result == [b, a, a]
