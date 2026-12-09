<?php
// Negative sample: whitelist map for the include, escapeshellarg for the shell.
declare(strict_types=1);

$map = ['home' => 'pages/home.php', 'about' => 'pages/about.php'];
$key = $_GET['p'] ?? 'home';

if (!array_key_exists($key, $map)) {
    $key = 'home';
}

$template = $map[$key];
include $template;

$host = escapeshellarg($_GET['host'] ?? '127.0.0.1');
$output = shell_exec('ping -c 1 ' . $host);

echo $output;
