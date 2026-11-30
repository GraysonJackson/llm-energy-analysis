"""Small authored fixtures for the training pipeline checks."""


def corpus():
    rows = []

    def add(domain, split, source, examples):
        for index, (prompt, answer) in enumerate(examples, 1):
            rows.append({'id': f'{domain}-{split}-{index:02}', 'domain': domain, 'split': split,
                         'source_group': source, 'prompt': prompt, 'answer': str(answer)})

    add('coding', 'train', 'expression-drills', [
        (f'What integer does this Python expression return? {expression}', answer)
        for expression, answer in [('len([2, 4, 6])', 3), ('sum([3, 4, 5])', 12), ('max(3, 8, 5)', 8),
                                   ('min(4, -2, 9)', -2), ('19 // 4', 4), ('19 % 4', 3), ('abs(-7)', 7),
                                   ('len("rain")', 4), ('int(True)', 1), ('2 ** 4', 16),
                                   ('sum(range(4))', 6), ('len(set([1, 1, 3]))', 2)]])
    add('coding', 'validation', 'slice-lab', [
        ('In Python x = [1, 7, 9, 11]. What is x[-1]?', 11), ('How many elements are in [0, 1, 2, 3, 4][1:4]?', 3),
        ('What is the numeric element at position 0 of (6, 4)?', 6), ('What does [2, 5, 7][::-1][0] select?', 7)])
    add('coding', 'test', 'counter-programs', [
        ('A Python loop adds one to n for each item in [8, 9] starting from n = 10. Return the final integer.', 12),
        ('In Python, a dictionary starts as {"a": 2}; set d["b"] = 4. How many keys does it have?', 2),
        ('A program appends 7 to [4, 6], then removes 4. Return the first item.', 6),
        ('Start count at 0 and increment it only for even values in [5, 6, 8, 9, 10]. Return count.', 3)])

    add('document_qa', 'train', 'workshop-inventory', [
        (f'Workshop record: Bin {bin_id} has {count} spools. The other bin is locked. How many spools are in bin {bin_id}?', count)
        for bin_id, count in enumerate((8, 3, 12, 5, 14, 7, 2, 16, 21, 4, 9, 11), 1)])
    add('document_qa', 'validation', 'tool-loan-guide', [
        ('Loan guide: power saws can be borrowed for four days and clamps for seven. How many days for a clamp?', 7),
        ('Loan guide: overdue hand drills cost 3 credits per day and saws cost 5. What is the drill daily charge?', 3),
        ('Rules: each pass permits two extensions. How many extensions are permitted?', 2),
        ('The minimum borrower age in this guide is 18. Return the minimum age.', 18)])
    add('document_qa', 'test', 'community-hall-handbook', [
        ('Handbook: Hall A seats 32 people. Hall B seats 18. What is the stated capacity of Hall B?', 18),
        ('Notes: the morning hall booking requires a 15-credit deposit. The evening one requires 25. Return the morning deposit.', 15),
        ('Schedule: Room 2 closes at hour 20 and Room 3 closes at hour 17. Give the closing hour for Room 2 as an integer.', 20),
        ('Handbook edition 2025 says one key is issued per booking. How many keys come with one booking?', 1)])

    add('defensive_logs', 'train', 'printer-count-records', [
        (f'Invented printer log: [A] job={i} queued pages=40; [B] job={i} complete pages={pages}. How many pages does the completion record report?', pages)
        for i, pages in enumerate((2, 1, 9, 8, 4, 7, 10, 11, 3, 5, 6, 12), 1)])
    add('defensive_logs', 'validation', 'backup-inventory-events', [
        ('Invented backup journal: trial scanned 8 files, copied 5 files. How many files did it copy?', 5),
        ('Invented trial: 4 attempts failed, 13 succeeded. Give the success count.', 13),
        ('Invented record: 3 restores queued; 2 completed. Give the completed count.', 2),
        ('Invented entry: slot=3 written=9 verified=6. How many records were verified?', 6)])
    add('defensive_logs', 'test', 'hall-occupancy-audit', [
        ('Synthetic gate ledger: at 10:02 badge accepted; at 10:03 sensor count 2; at 10:05 sensor count 6. Read the last count.', 6),
        ('Synthetic maintenance ledger: 12 checks scheduled; 9 marked done; 3 cancelled. Give the done count.', 9),
        ('Synthetic attendance log: shift A recorded 11 entries, shift B recorded 14. Report the entries in shift A.', 11),
        ('Synthetic vehicle log: gate opened 5 times; alarm triggered once. How many gate openings were recorded?', 5)])

    add('reasoning', 'train', 'supply-arithmetic', [
        (f'Stock starts with {stock} markers. A group uses {used}. How many markers remain?', stock - used)
        for stock, used in [(12, 8), (11, 2), (17, 4), (19, 10), (6, 1), (12, 6),
                            (25, 18), (37, 21), (13, 10), (15, 7), (24, 3), (23, 11)]])
    add('reasoning', 'validation', 'equal-packets', [
        ('Four equal packs hold three bolts each. How many bolts altogether?', 12),
        ('Twenty clips are split evenly into five bins. How many clips per bin?', 4),
        ('Seven notebooks are delivered and three more arrive. How many notebooks arrived?', 10),
        ('Two carts carry 11 and 7 items. What is the combined load?', 18)])
    add('reasoning', 'test', 'event-count-problems', [
        ('A group reserved 24 seats. Six reservations were cancelled. How many remain reserved?', 18),
        ('Three workshops cap attendance at eight each. How many attendees fit across them?', 24),
        ('A trip has 18 participants. They form three equal teams. How many are on a team?', 6),
        ('A field trip received 9 registrations before lunch and 5 afterward. What is the total?', 14)])

    add('regression', 'test', 'mixed-sanity-cases', [
        ('Give the number of letters in the word cedar as an integer.', 5),
        ('Give the number of hours in a day as an integer.', 24),
        ('How many sides does a square have? Give the integer.', 4),
        ('Give the number that immediately follows 31.', 32)])
    return rows


def validate(rows):
    groups = {}
    ids = set()
    prompts = set()
    for row in rows:
        prompt = ' '.join(row['prompt'].casefold().split())
        if row['id'] in ids or prompt in prompts:
            raise ValueError('Training fixtures contain a duplicate ID or prompt')
        if groups.setdefault(row['source_group'], row['split']) != row['split']:
            raise ValueError('A training source group crosses evaluation splits')
        ids.add(row['id'])
        prompts.add(prompt)
