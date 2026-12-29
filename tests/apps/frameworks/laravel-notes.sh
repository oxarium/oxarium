# Its page writes in a transaction of several statements, each with the name that PDO gives it.
composer create-project laravel/laravel laravel-notes
put database/migrations/2026_01_01_000000_create_notes_table.php <<'P'
<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::create('notes', function (Blueprint $table) {
            $table->id();
            $table->string('text');
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('notes');
    }
};
P
cat >> "$made/$name/routes/web.php" <<'P'

Route::get('/notes', fn () => \Illuminate\Support\Facades\DB::transaction(function () {
    $notes = fn () => \Illuminate\Support\Facades\DB::table('notes');
    $id = $notes()->insertGetId(['text' => 'one']);
    $notes()->where('id', $id)->update(['text' => 'two']);

    return ['notes' => $notes()->where('text', 'two')->count() > 0];
}));
P
path=/notes text='"notes":true' also=("/ 200 Laravel" "/up 200")
