<?php
// Deliberately vulnerable fixture: local file inclusion + command injection.
declare(strict_types=1);

$page = $_GET['page'] ?? 'home';
$theme = 'dark';

// 1) file inclusion: the include path is attacker-controlled
include $page . '.php';

// 2) shell sink: the ping target is concatenated into a command string
$target = $_POST['target'] ?? '127.0.0.1';
$output = shell_exec('ping -c 1 ' . $target);

echo $output;
