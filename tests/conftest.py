"""Paid requests require an explicit local pytest switch."""


def pytest_addoption(parser):
    parser.addoption(
        "--hud-live",
        action="store_true",
        help="Run the blank HUD comparisons through OpenRouter (up to 20 requests)",
    )
    parser.addoption(
        "--m1-live",
        action="store_true",
        help="Run the synthetic M1 conversations through OpenRouter (up to $0.06 per run)",
    )
