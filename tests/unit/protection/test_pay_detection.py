from time import perf_counter

import pytest

from knowledge_base.protection.pay_detection import has_pay_column, mentions_amount, mentions_pay, tells_pay

TELLS_PAY = [
    "Sara Khan's salary is $200,000 a year.",
    "Salary: 85",
    "SALARY - PKR 450000",
    "Ali gets 200k.",
    "Ali gets 200k, more than Omar.",
    "Ali takes home two hundred a year.",
    "Omar earns 5,000 per month",
    "She makes 95 an hour.",
    "He is paid 1.2 lakh monthly.",
    "Their compensation package totals €120.000.",
    "Annual CTC of 24 lakhs",
    "Band 4 pays 90,000 to 110,000 in base pay.",
    "Sara got a 10% salary raise.",
    "Omar has a six-figure salary.",
    "The bonus was fifteen thousand rupees.",
    "Ali was offered £70k",
    "wages rose to 18.50",
    "Her remuneration: USD 9000",
    "Payroll for March came to 1,250,000.",
    "Sara: 200,000 USD per annum",
    "Sara - $16,500/month",
    "Day rate of 650 for contractors",
]

SAYS_NOTHING_OF_PAY = [
    "You get 90 days of paid parental leave.",
    "Salaries are paid on the 25th of each month.",
    "Salary reviews happen every April.",
    "The 2026 salary review starts in 3 weeks.",
    "Payslips are kept for 7 years.",
    "Error ERR_CONN_4012 means the peer closed the connection.",
    "The server gets 200k requests a day.",
    "The plant makes 200 cars a year.",
    "Our office has 450 desks on 3 floors.",
    "The laptop allowance is $1,500.",
    "The gateway answers 429 when a team is over its budget.",
    "Revenue grew to $4 million a year.",
]


@pytest.mark.parametrize("text", TELLS_PAY)
def test_every_way_of_telling_pay_is_caught(text: str) -> None:
    assert tells_pay(text)


@pytest.mark.parametrize("text", SAYS_NOTHING_OF_PAY)
def test_other_text_is_kept(text: str) -> None:
    assert not tells_pay(text)


def test_a_pay_word_and_an_amount_are_told_apart_for_neighbouring_paragraphs() -> None:
    assert mentions_pay("Sara's salary is below.")
    assert not mentions_amount("Sara's salary is below.")
    assert mentions_amount("$200,000")
    assert not mentions_pay("$200,000")


@pytest.mark.parametrize(
    "table",
    [
        "| Name | Salary |\n|---|---|\n| Ali | n/a |",
        "Name\tBase pay (USD)\tStart",
        "name,gross_salary,team",
        "Employee; Bonus; Team",
    ],
)
def test_a_table_with_a_pay_column_is_seen(table: str) -> None:
    assert has_pay_column(table)


@pytest.mark.parametrize(
    "text", ["| Name | Team |\n|---|---|\n| Ali | Pay |", "Ask HR about salary, leave and travel."]
)
def test_other_tables_and_lists_are_not_pay_tables(text: str) -> None:
    assert not has_pay_column(text)


@pytest.mark.parametrize("unit", ["1 ", "a ", "1,", "two ", "$1 ", "makes a ", "salary 1 "])
def test_hostile_text_cannot_keep_the_check_busy(unit: str) -> None:
    text = unit * 10_000
    started = perf_counter()
    tells_pay(text)
    mentions_amount(text)
    assert perf_counter() - started < 2


def test_a_long_table_cannot_keep_the_column_check_busy() -> None:
    table = "| Staff |  |\n" + "| Salary | Office |\n" * 20_000
    started = perf_counter()
    assert not has_pay_column(table)
    assert has_pay_column(table + "| 212346 | Lahore |")
    assert perf_counter() - started < 2
