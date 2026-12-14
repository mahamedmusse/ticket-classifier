-- name: count_by_category
-- How many tickets Claude put in each category
SELECT claude_category AS category,
       COUNT(*)        AS tickets
FROM predictions
GROUP BY claude_category
ORDER BY tickets DESC, category;

-- name: accuracy
-- Overall agreement between Claude and my labels
SELECT COUNT(*)                                                   AS total,
       SUM(CASE WHEN p.claude_category = t.my_label THEN 1 ELSE 0 END) AS correct,
       ROUND(100.0 * SUM(CASE WHEN p.claude_category = t.my_label THEN 1 ELSE 0 END)
             / COUNT(*), 1)                                       AS accuracy_pct
FROM tickets t
JOIN predictions p ON p.ticket_id = t.ticket_id;

-- name: mismatches
-- Tickets where Claude disagreed with me
SELECT t.ticket_id,
       t.my_label,
       p.claude_category,
       p.summary
FROM tickets t
JOIN predictions p ON p.ticket_id = t.ticket_id
WHERE p.claude_category <> t.my_label
ORDER BY t.ticket_id;

-- name: side_by_side
-- My count vs. Claude's count per category
SELECT t.my_label                                   AS category,
       COUNT(*)                                     AS my_count,
       (SELECT COUNT(*) FROM predictions p2
         WHERE p2.claude_category = t.my_label)     AS claude_count
FROM tickets t
GROUP BY t.my_label
ORDER BY t.my_label;
