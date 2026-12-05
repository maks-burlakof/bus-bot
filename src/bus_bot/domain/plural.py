def plural(value: int, variants: str) -> str:
    parts = variants.split(",")
    number = abs(int(value))
    if number % 10 == 1 and number % 100 != 11:
        index = 0
    elif 2 <= number % 10 <= 4 and (number % 100 < 10 or number % 100 >= 20):
        index = 1
    else:
        index = 2
    return parts[index]
