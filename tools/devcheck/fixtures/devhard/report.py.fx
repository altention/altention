def line(name, price, qty):
    cents = int(price * 100) * qty
    return "%s x%d  $%d.%02d" % (name, qty, cents // 100, cents % 100)
